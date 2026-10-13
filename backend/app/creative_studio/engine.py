import hashlib
import json
import os
import threading
import time
from pathlib import Path
from .contracts import Request


class Engine:
    def __init__(self,store,provider_factory):
        self.store=store;self.factory=provider_factory;self.slots=threading.Semaphore(2)

    def run(self,ident):
        with self.slots:self.execute(ident)

    def execute(self,ident):
        j=self.store.get(ident)
        if not j or j['status']!='queued':return
        directory=self.store.root/'jobs'/ident;directory.mkdir(exist_ok=True)
        try:
            with (directory/'submitted.lock').open('x') as f:f.write(str(time.time()));f.flush();os.fsync(f.fileno())
        except FileExistsError:return
        start=time.monotonic();outputs=[];calls=[];stage='planning'
        req=Request.model_validate(j['request']);provider=self.factory()
        def update(**kw):self.store.update(ident,**kw)
        def record(kind,u):
            calls.append(dict(kind=kind,usage=u,actual_cost=None));update(usage=calls)
        try:
            originals=[]
            for i,r in enumerate(req.references):
                path=self.store.file_path(r.file_id);raw=path.read_bytes()
                if hashlib.sha256(raw).hexdigest()!=self.store.file(r.file_id)['sha256']:raise ValueError('原图发生变化')
                copy=directory/(f'original-{i}'+path.suffix);copy.write_bytes(raw);originals.append(copy)
            prompt=j['compiled']['prompt'];plan=None;copy_lines=[]
            if req.parent_id:
                parent=self.store.get(req.parent_id,include_deleted=True)
                plan=parent.get('plan');copy_lines=(plan or {}).get('copy',[])
                prompt='图1是需要修改的候选；图2开始为原始参考，角色按原始要求的顺序对应。只执行明确的修改，保留其他正确商品细节与文字。\n修改要求：'+req.edit_instruction+'\n原制作要求：'+(parent.get('final_prompt') or parent['compiled']['prompt'])
                originals_for_generation=[self.store.file_path(req.parent_output_id)]+originals
            elif req.ai_plan:
                update(status='planning')
                plan,u=provider.plan(prompt,originals,req.model_copy(update={'copy_mode':j['compiled']['selection']['copy_mode'],'copy_text':j['compiled']['selection'].get('copy_text','')}));record('planning',u)
                copy_lines=plan.get('copy',[])
                prompt=plan['prompt']+'\n最终约束：只生成一张，尺寸'+req.size+'；所有参考图的角色及顺序保持不变。'
                prompt+='\n冻结文案：'+json.dumps(copy_lines,ensure_ascii=False)
                prompt+=j['compiled'].get('design_rules','')+'\n最终只呈现冻结文案，遵守已选文案模式。'
                if j['compiled']['selection']['copy_mode']=='none':prompt+='\n不添加任何叠加文案，保留商品原有印字。'
                originals_for_generation=originals
            else:
                # 文案由需求推导（compiler 已算好），不再读请求里的字段：
                # 那是**第二个真相来源**，会与需求自相矛盾而用户看不见。
                selection=j['compiled']['selection']
                if selection['copy_mode']=='exact':copy_lines=[selection.get('copy_text','')]
                originals_for_generation=originals
            (directory/'prompt.txt').write_text(prompt,encoding='utf-8')
            (directory/'design.json').write_text(json.dumps(j['compiled'],ensure_ascii=False,indent=2),encoding='utf-8')
            update(plan=plan,final_prompt=prompt)
            best=None;best_audit=None
            for index in range(req.max_iterations+1):
                stage='generating';update(status='generating' if index==0 else 'correcting')
                current=prompt if index==0 else ('图1为当前候选，图2起为原始参考。保留正确商品和文案，只修正以下问题：'+json.dumps(best_audit['issues'],ensure_ascii=False)+'\n原设计：'+prompt)
                refs=originals_for_generation if index==0 else [self.store.file_path(best['id'])]+originals
                (directory/f'prompt-{index}.txt').write_text(current,encoding='utf-8')
                raw,u=provider.generate(current,refs,req.size,req.model_id)
                # Persist paid bytes before any inspection can fail.
                (directory/f'output-{index}.bin').write_bytes(raw)
                f=self.store.add_file(raw,f'创作-{ident[:6]}-v{index+1}.png','output')
                output={**f,'index':index,'review':None};outputs.append(output);record('image',u)
                if best is None:best=output
                update(outputs=outputs,selected_output_id=best['id'])
                if f'{f["width"]}x{f["height"]}'!=req.size:
                    update(status='needs_review',error='图片已保留，但返回尺寸与请求不同，未自动裁切或拉伸。');break
                if not req.auto_review:
                    update(status='completed',review_note='未运行自动检查，请核对商品和文字。');break
                stage='reviewing';update(status='reviewing')
                audit,u=provider.review(prompt,originals,self.store.file_path(f['id']),copy_lines);record('review',u)
                if type(audit.get('passed')) is not bool or not isinstance(audit.get('issues'),list) or not all(isinstance(x,str) for x in audit['issues']):raise ValueError('审核格式无效')
                output['review']=audit
                if audit['passed'] and audit['issues']:audit['passed']=False
                improved=best_audit is None or audit['passed'] or len(audit['issues'])<len(best_audit['issues'])
                if improved:best=output;best_audit=audit
                update(outputs=outputs,selected_output_id=best['id'])
                if audit['passed']:
                    update(status='completed',review_note='视觉模型检查通过，仍需人工核对商品。');break
                if not improved or index==req.max_iterations:
                    update(status='needs_review',review_note='已保留候选；检查仍有问题，未继续生成。');break
        except Exception as error:
            if stage=='planning':
                for item in getattr(error,'planning_usage',[]):record('planning',item)
                detail=getattr(error,'safe_plan_error','设计规划未完成')
                message=detail+'。未调用生图模型；文字规划可能已产生费用。请调整需求后重新确认。'
            else:
                message=('图片已保留，自动检查未完成。' if outputs else '本次请求未能完成，结果可能未知。')+'未自动重试，请核对服务商记录。'
            update(status='needs_review' if outputs else 'failed_or_uncertain',error=message,error_type=type(error).__name__,failure_stage=stage)
        finally:update(elapsed_seconds=round(time.monotonic()-start,2))
