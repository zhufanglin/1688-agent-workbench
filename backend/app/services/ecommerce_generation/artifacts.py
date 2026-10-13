"""Standalone Seedream image feasibility runner. No application or Codex dependency."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import time
from PIL import Image

def write_json(path, data):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    temp.replace(path)

def openai_adapter(client):
    def call(**kwargs):
        payload={k:kwargs[k] for k in ('model','prompt','size','n')}
        payload.update(output_format='png',quality='high')
        references=kwargs.get('extra_body',{}).get('image',[])
        if references:
            images=[]
            for index,reference in enumerate(references):
                header,encoded=reference.split(',',1)
                mime=header[5:].split(';')[0]
                suffix={'image/png':'png','image/jpeg':'jpg','image/webp':'webp'}[mime]
                images.append((f'reference-{index}.{suffix}',base64.b64decode(encoded),mime))
            return client.images.edit(**payload,image=images)
        return client.images.generate(**payload)
    return call

def prepare(prompt, images, out, model, size, provider='ark'):
    if provider not in ('ark','openai'): raise ValueError('Unsupported provider')
    text=prompt.read_text(encoding='utf-8')
    if not text.strip(): raise ValueError('Empty prompt')
    sources=[]
    for path in images:
        raw=path.read_bytes()
        with Image.open(io.BytesIO(raw)) as img:
            mime=Image.MIME[img.format]; img.verify()
        sources.append((raw,path.suffix,mime))
    out.mkdir(parents=True,exist_ok=False)
    (out/'prompt.txt').write_text(text,encoding='utf-8')
    refs=[]
    for n,(raw,suffix,mime) in enumerate(sources):
        name=f'input-{n}{suffix}'; (out/name).write_bytes(raw)
        refs.append(dict(file=name,mime=mime,sha256=hashlib.sha256(raw).hexdigest()))
    write_json(out/'request.json',dict(provider=provider,model=model,size=size,prompt_sha256=hashlib.sha256(text.encode()).hexdigest(),images=refs,n=1))

def execute(out, generate):
    request=json.loads((out/'request.json').read_text(encoding='utf-8'))
    prompt=(out/'prompt.txt').read_text(encoding='utf-8')
    if hashlib.sha256(prompt.encode()).hexdigest()!=request['prompt_sha256']: raise ValueError('Prompt changed')
    refs=[]
    for ref in request['images']:
        raw=(out/ref['file']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=ref['sha256']: raise ValueError('Reference changed')
        refs.append('data:'+ref['mime']+';base64,'+base64.b64encode(raw).decode())
    # Exclusive durable claim: even timeouts/crashes never auto-replay a paid request.
    with (out/'submitted.lock').open('x') as claim:
        claim.write(str(time.time())); claim.flush(); os.fsync(claim.fileno())
    start=time.monotonic()
    report=dict(status='submitted',provider=request.get('provider','ark'),model=request['model'],actual_cost=None,automatic_retries=0)
    write_json(out/'report.json',report)
    try:
        extra=dict(watermark=False,sequential_image_generation='disabled')
        if refs: extra['image']=refs
        result=generate(model=request['model'],prompt=prompt,size=request['size'],n=1,response_format='b64_json',extra_body=extra)
        outputs=[]
        for n,item in enumerate(result.data or []):
            if not item.b64_json: raise ValueError('No inline image returned')
            raw=base64.b64decode(item.b64_json)
            # Save before inspection; never lose a paid output due to QA failure.
            path=out/f'output-{n}.bin'; path.write_bytes(raw)
            with Image.open(io.BytesIO(raw)) as image:
                width,height=image.size; fmt=image.format
                image.verify()
            suffix={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp'}.get(fmt,'.bin')
            final=path.with_suffix(suffix)
            if final!=path: path.replace(final)
            outputs.append(dict(file=final.name,width=width,height=height))
        if not outputs: raise ValueError('No output')
        usage=getattr(result,'usage',None)
        report.update(status='completed',outputs=outputs,usage=usage.model_dump() if hasattr(usage,'model_dump') else None)
    except Exception as error:
        report.update(status='failed_or_uncertain',error_type=type(error).__name__)
        raise
    finally:
        report['elapsed_seconds']=round(time.monotonic()-start,2)
        write_json(out/'report.json',report)
    return report

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['prepare','check','run'])
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--prompt',type=Path)
    parser.add_argument('--image',type=Path,action='append',default=[])
    parser.add_argument('--model')
    parser.add_argument('--provider',choices=['ark','openai'],default='ark')
    parser.add_argument('--size',default='1440x3120')
    parser.add_argument('--env-file',type=Path)
    args=parser.parse_args()
    if args.action=='prepare':
        if not args.prompt: parser.error('--prompt required')
        model=args.model or ('gpt-image-2' if args.provider=='openai' else 'doubao-seedream-5-0-260128')
        prepare(args.prompt,args.image,args.out,model,args.size,args.provider)
        print('Prepared; no API call.'); return
    from dotenv import dotenv_values
    config=dotenv_values(args.env_file) if args.env_file else {}
    request=json.loads((args.out/'request.json').read_text(encoding='utf-8'))
    provider=request.get('provider','ark')
    if provider not in ('ark','openai'): raise ValueError('Unsupported provider')
    key_name='OPENAI_API_KEY' if provider=='openai' else 'ARK_API_KEY'
    key=(os.environ.get(key_name) or config.get(key_name) or '').strip()
    if args.action=='check' or not key:
        ready=dict(provider=provider,model=request['model'],credential_configured=bool(key),required_variable=key_name,submitted=(args.out/'submitted.lock').exists(),network_calls=0)
        write_json(args.out/'preflight.json',ready)
        print(json.dumps(ready,ensure_ascii=False))
        if not key: raise SystemExit(2)
        return
    from openai import OpenAI
    # Use the explicitly configured provider endpoint; default to the official API.
    base=(os.environ.get('OPENAI_BASE_URL') or config.get('OPENAI_BASE_URL') or 'https://api.openai.com/v1') if provider=='openai' else (os.environ.get('ARK_BASE_URL') or config.get('ARK_BASE_URL') or 'https://ark.cn-beijing.volces.com/api/v3')
    with OpenAI(api_key=key,base_url=base,max_retries=0,timeout=240) as client:
        report=execute(args.out,openai_adapter(client) if provider=='openai' else client.images.generate)
    print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':
    try: main()
    except Exception as error:
        # Provider errors can contain headers or request details. Do not print them.
        print('Stopped: '+type(error).__name__+'. Check local report; no automatic retry.')
        raise SystemExit(1)
