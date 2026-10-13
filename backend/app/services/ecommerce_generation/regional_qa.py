"""Read-only region OCR and conservative candidate gating. No network calls."""
import argparse
import hashlib
import json
import unicodedata
from pathlib import Path

def normalize(text):
    # Normalize equivalent width and whitespace, but preserve punctuation.
    return ''.join(unicodedata.normalize('NFKC',text).split())

def bounds(row):
    xs,ys=zip(*row['box'])
    return min(xs),min(ys),max(xs),max(ys)

def reading_order(rows):
    lines=[]
    for row in sorted(rows,key=lambda r:bounds(r)[1]):
        x,y,right,bottom=bounds(row)
        line=next((line for line in lines if min(bottom,line['bottom'])-max(y,line['top']) > .5*min(bottom-y,line['bottom']-line['top'])),None)
        if line is None:
            line={'top':y,'bottom':bottom,'rows':[]};lines.append(line)
        line['rows'].append(row)
    return [row for line in lines for row in sorted(line['rows'],key=lambda r:bounds(r)[0])]

def assess(rows, manifest):
    fields=[];assigned=set();ids=set()
    for spec in manifest['fields']:
        if spec['id'] in ids: raise ValueError('Duplicate field ID')
        ids.add(spec['id']);x0,y0,x1,y1=spec['rect']
        if x1<=x0 or y1<=y0: raise ValueError('Invalid region')
        selected=[]
        for i,row in enumerate(rows):
            x,y,r,b=bounds(row)
            if x0<=(x+r)/2<x1 and y0<=(y+b)/2<y1:
                if i in assigned: raise ValueError('OCR row belongs to overlapping fields')
                assigned.add(i);selected.append(row)
        selected=reading_order(selected)
        actual=''.join(r['text'] for r in selected)
        confidence=min((r['confidence'] for r in selected),default=0)
        if not selected: status='missing_or_unreadable'
        elif confidence<manifest.get('min_confidence',.9): status='uncertain'
        elif normalize(actual)==normalize(spec['expected']): status='matched'
        else: status='mismatch'
        fields.append({**spec,'observed':actual,'confidence':confidence,'status':status,'ocr_rows':selected})
    return {'fields':fields,'matched_count':sum(f['status']=='matched' for f in fields),'field_count':len(fields),
            'unassigned_rows':[r for i,r in enumerate(rows) if i not in assigned],
            'visual_review_required':True,'scope':'Only specified regions; unassigned and packaging text are not accepted automatically.'}

def choose_candidate(best,candidate,product_preserved=None,layout_preserved=None):
    signature=lambda a:[(f['id'],f['expected'],f['rect'],f.get('kind')) for f in a['fields']]
    if signature(best)!=signature(candidate): raise ValueError('Different evaluation manifests')
    old={f['id'] for f in best['fields'] if f['status']=='matched'}
    new={f['id'] for f in candidate['fields'] if f['status']=='matched'}
    if old-new: return {'decision':'keep_best','reason':'Previously correct field regressed','regressions':sorted(old-new)}
    if not new-old: return {'decision':'keep_best','reason':'No verified text improvement'}
    if product_preserved is False or layout_preserved is False:
        return {'decision':'keep_best','reason':'Product or layout review failed'}
    if product_preserved is not True or layout_preserved is not True:
        return {'decision':'review_required','reason':'OCR gain alone cannot establish product or layout preservation'}
    return {'decision':'accept_candidate','improved_fields':sorted(new-old),'publish_ready':False}

def audit_image(image,manifest):
    from rapidocr_onnxruntime import RapidOCR
    from PIL import Image
    raw=image.read_bytes();digest=hashlib.sha256(raw).hexdigest()
    with Image.open(image) as im:
        if list(im.size)!=manifest['canvas']: raise ValueError('Image size differs from region coordinates')
    result,_=RapidOCR()(str(image))
    rows=[{'box':r[0],'text':r[1],'confidence':float(r[2])} for r in result or []]
    if hashlib.sha256(image.read_bytes()).hexdigest()!=digest: raise ValueError('Source changed during OCR')
    a=assess(rows,manifest)
    a.update(image=str(image.resolve()),image_sha256=digest,canvas=manifest['canvas'],
             manifest_sha256=hashlib.sha256(json.dumps(manifest,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),source_unchanged=True)
    return a

def correction_prompt(audit,confirmed_ids):
    fields={f['id']:f for f in audit['fields']}
    selected=[]
    for ident in confirmed_ids:
        f=fields[ident]
        if f['status']=='matched': raise ValueError('Do not correct a matched field')
        selected.append({k:f[k] for k in ('id','rect','expected','observed')})
    if not selected: raise ValueError('No visually confirmed issues selected')
    return ('Edit image 1, the current BEST full detail page; image 2 is the original product reference. '
            'Only address the visually confirmed text issues below, coordinates in image 1 pixels. '
            'Keep ALL complete copy, small text, line wraps, overall layout, photography, product geometry, logo and package artwork. '
            'Do not replace correct content, delete supporting text or enlarge everything into headlines. '
            'Use exact expected wording with standard glyphs. Return one complete corrected image. '
            'Coordinates are guidance only, not a mask; all output regions will be reviewed.\n'+json.dumps(selected,ensure_ascii=False,indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='action',required=True)
    a=sub.add_parser('audit');a.add_argument('--image',type=Path,required=True);a.add_argument('--manifest',type=Path,required=True);a.add_argument('--out',type=Path,required=True)
    c=sub.add_parser('compare');c.add_argument('--best',type=Path,required=True);c.add_argument('--candidate',type=Path,required=True);c.add_argument('--review',type=Path);c.add_argument('--out',type=Path,required=True)
    r=sub.add_parser('prompt');r.add_argument('--audit',type=Path,required=True);r.add_argument('--confirmed-field',action='append',required=True);r.add_argument('--out',type=Path,required=True)
    args=p.parse_args();read=lambda path:json.loads(path.read_text(encoding='utf-8-sig'))
    if args.action=='audit': value=audit_image(args.image,read(args.manifest))
    elif args.action=='prompt':
        a=read(args.audit)
        if hashlib.sha256(Path(a['image']).read_bytes()).hexdigest()!=a['image_sha256']: raise ValueError('Audited image changed')
        args.out.write_text(correction_prompt(a,args.confirmed_field),encoding='utf-8');print('Correction prompt prepared; no API call');return
    else:
        best,candidate=read(args.best),read(args.candidate)
        for a in (best,candidate):
            if hashlib.sha256(Path(a['image']).read_bytes()).hexdigest()!=a['image_sha256']: raise ValueError('Audited image changed')
        review=read(args.review) if args.review else {}
        if review and (review.get('best_sha256')!=best['image_sha256'] or review.get('candidate_sha256')!=candidate['image_sha256'] or not review.get('evidence')):
            raise ValueError('Visual review must bind both images and include evidence')
        value=choose_candidate(best,candidate,review.get('product_preserved'),review.get('layout_preserved'))
        value.update(best_image=best['image'],candidate_image=candidate['image'],selected_image=candidate['image'] if value['decision']=='accept_candidate' else best['image'])
    args.out.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in value.items() if k in ('decision','reason','matched_count','field_count','selected_image')},ensure_ascii=False))

if __name__=='__main__': main()
