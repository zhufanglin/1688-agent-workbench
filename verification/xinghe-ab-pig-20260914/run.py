"""One initial image per arm; reuse project providers without changing production."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parents[1]/'backend'))
import json, hashlib, time, shutil
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from app.config import Settings
from app.services.ark_skill_loader import ArkSkillLoader
from app.services.ecommerce_generation.provider import Providers
from app.services.ecommerce_generation.contracts import JobRequest, quality
from app.services.ecommerce_generation.engine import image_prompt, read_ocr

def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')

profile=ArkSkillLoader().load('xinghe-ecommerce-detail-ark')
settings=Settings()
source=Path('C:/Users/30290/Desktop/电商部署/微信图片_20260913220630_152_10.jpg')
rules=('以下是星河详情设计规则，只应用其中适合本商品的设计部分。用户要求单张1440x3120淘宝详情长图；将模块组织在这一张长图内部，不输出多张3:4图片。'
       '保持当前事实约束、JSON契约与字数限制；不强行画无依据的功能流程、对比或参数。\n'+profile.content)

class ArmProvider(Providers):
    def __init__(self,enabled):
        super().__init__(settings);self.enabled=enabled
    def json_call(self,directory,prompt,images):
        if self.enabled and directory.name in ('plan-call','copy-check'):
            prompt+='\n'+rules
        return super().json_call(directory,prompt,images)

def run(label,enabled):
    folder=ROOT/label
    folder.mkdir(exist_ok=False)
    original=folder/'original.jpg';shutil.copyfile(source,original)
    req=JobRequest(request_id='pig-ab-'+label,reference_file_id='test-original',brief='做一张淘宝商品详情长图',image_type='detail',style='auto',max_iterations=0)
    save(folder/'request.json',req.model_dump())
    save(folder/'provenance.json',{'arm':label,'skill':profile.source_metadata() if enabled else None,'image_model':settings.ecommerce_image_model,'vision_model':settings.ecommerce_vision_model,'provider':settings.ecommerce_image_provider,'source_sha256':hashlib.sha256(original.read_bytes()).hexdigest(),'max_iterations':0,'scope':'isolated strategy test, not production integration'})
    if enabled:(folder/'skill-rules.txt').write_text(rules,encoding='utf-8')
    p=ArmProvider(enabled);start=time.monotonic();result={'arm':label,'status':'running'}
    try:
        print(label+' planning',flush=True)
        plan=p.plan(folder/'plan-call',req,original)
        (folder/'plan.json').write_text(plan.model_dump_json(indent=2),encoding='utf-8')
        prompt=image_prompt(req,plan,req.size)
        if enabled:prompt+='\n'+rules+'\n最终只绘制冻结规划中的文案。'
        print(label+' generating',flush=True)
        path=p.image(folder/'image-0',prompt,[original],req.size)
        shutil.copyfile(path,folder/'result.png');result['image']=str(folder/'result.png')
        save(folder/'result.json',result)
        print(label+' image saved; reviewing',flush=True)
        rows=read_ocr(path);save(folder/'ocr.json',rows)
        review=p.review(folder/'review-0',req,plan,original,path,rows)
        with Image.open(path) as im:audit=quality(plan,review,rows,im.size)
        save(folder/'quality.json',audit)
        result['status']='auto_passed' if audit['passed'] else 'needs_review'
    except Exception as e:
        result.update(status='failed_or_uncertain',error_type=type(e).__name__)
    finally:
        p.close()
        result['wall_seconds']=round(time.monotonic()-start,2)
        result['calls']=[{'stage':f.parent.name,**json.loads(f.read_text(encoding='utf-8'))} for f in sorted(folder.glob('*/report.json'))]
        result['actual_cost']=None
        save(folder/'result.json',result)
        print(label+' '+result['status'],flush=True)
    return result

if __name__=='__main__':
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda pair:run(*pair),[('A-current',False),('B-xinghe',True)]))
    save(ROOT/'summary.json',results)
    print('Both arms finished',flush=True)
