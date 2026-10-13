import json
import hashlib
from pathlib import Path
from PIL import Image
from .contracts import JobRequest, quality, selection_reason
from .provider import type_rule, DesignPlanError
from .design_strategy import load_strategy, metadata, instructions


OUTCOMES={
 'quality_passed':'自动检查通过，仍需核对商品和文字后使用。',
 'iteration_limit':'已达到本次批准的修正上限，候选仍有问题，需要核对。',
 'text_regression':'修正版破坏了原本正确的文字，已保留上一候选并停止。',
 'product_unverified':'修正版的商品外观仍未通过核对，已保留上一候选并停止。',
 'layout_unverified':'修正版的构图仍未通过核对，已保留上一候选并停止。',
 'more_issues':'修正版出现更多问题，已保留上一候选并停止。',
 'no_improvement':'修正版没有明确改善，已保留上一候选并停止。',
 'planning_rejected':'设计文案仍包含内部章节标签，已停止，尚未调用生图模型。',
 'execution_failed':'生成或检查未能完成，已有候选已保留，请核对后再处理。',
}


def read_ocr(path):
    from rapidocr_onnxruntime import RapidOCR
    before=hashlib.sha256(path.read_bytes()).hexdigest()
    rows,_=RapidOCR()(str(path))
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before
    return [{'box':b,'text':t,'confidence':float(c)} for b,t,c in rows or []]


def image_prompt(request,plan,size,strategy=None):
    identity=('纯文生图：无商品原图，按需求与冻结规划设计概念素材，不能证明真实商品外观或参数。'
              '仅按已确认资料呈现事实，不编造功效、认证、性能或品牌授权。'
              if request.generation_mode=='text' else
              '第一张参考只锁定原商品身份，不参考任何历史生成图。'
              '不能改变商品颜色、Logo、图案、零件位置、结构、数量；不确定的部位不要臆造。')
    return ('生成一张完整电商成品图，尺寸'+size+'。全部画面与中文由生图模型直接生成。'
     +identity+type_rule(request)+
     '下面冻结文案必须逐字绘制，id不画入图。普通清晰中文印刷体，保留短说明小字，合理断行，不增加任何其他文字。'
     '\n商品规划：'+plan.model_dump_json()+'\n已确认资料：'+json.dumps(request.confirmed_facts,ensure_ascii=False)
     +instructions(strategy or load_strategy(request.image_type))+'\n最终只绘制冻结规划中的文案。')


def correction(request,plan,audit):
    identity=('仅有图1本任务当前最佳候选，无商品原图；这是概念素材，按冻结设计要求修正，不视为实物证据。'
              if request.generation_mode=='text' else
              '修正图1本任务当前最佳候选；图2为原始商品依据。若存在商品结构问题，以图2为准纠正该部位。')
    targets={
        'text_repairs':[{k:f.get(k) for k in ('id','expected','observed','rect','status')}
                        for f in audit.get('fields',[]) if f.get('id') not in audit.get('matched_ids',[])],
        'preserve_text_ids':audit.get('matched_ids',[]),
        'visual_issues':audit.get('issues',[]),
        'product_status':audit.get('product_status'), 'layout_status':audit.get('layout_status'),
    }
    return (identity+'保留已正确的商品细节、文案及未被指出有问题的设计区域。'
      '审核指出构图、景别、重复整机或图文不对应时，允许调整问题区域的构图和摄影尺度，按冻结规划重做该区域；不可锁死错误布局。'
      '只有文字问题时保持布局，仅修正相应文字。冻结文案内容不变。只修正下面明确问题；'
      '不可为了改字删除小字，不增加文字，不改变已正确商品。'
      '输出一张完整图。框坐标为原图像素提示，不是真实蒙版。请逐字核对冻结文案。'
      '\n冻结规划：'+plan.model_dump_json()+'\n修正清单：'+json.dumps(targets,ensure_ascii=False))


class Engine:
    def __init__(self,store,provider,persist,ocr=read_ocr):
        self.store=store;self.provider=provider;self.persist=persist;self.ocr=ocr

    def run(self,ident,source: Path | None):
        if not self.store.claim(ident):return
        job=self.store.get(ident);req=JobRequest.model_validate(job['request']);root=self.store.directory(ident)
        attempts=[];best=None;best_path=None;stop_reason='iteration_limit'
        try:
            strategy=load_strategy(req.image_type)
            expected=(job.get('approval') or {}).get('design_strategy')
            if expected is not None and expected!=metadata(strategy):
                raise DesignPlanError('design_strategy_changed')
            self.provider.design_strategy=strategy
            (root/'design-strategy.json').write_text(json.dumps(strategy,ensure_ascii=False,indent=2),encoding='utf-8')
            self.store.update(ident,design_strategy=metadata(strategy))
            # Durable original snapshot, no later filesystem source changes influence generation.
            original=None
            if req.generation_mode=='reference':
                if source is None:raise ValueError('reference source required')
                raw=source.read_bytes();original=root/('original'+source.suffix);original.write_bytes(raw)
                self.store.update(ident,reference_sha256=hashlib.sha256(raw).hexdigest())
            else:
                if source is not None:raise ValueError('text source forbidden')
                self.store.update(ident,reference_sha256=None)
            plan=self.provider.plan(root/'plan-call',req,original)
            (root/'plan.json').write_text(plan.model_dump_json(indent=2),encoding='utf-8')
            self.store.update(ident,plan=plan.model_dump())
            size=req.size
            for index in range(req.max_iterations+1):
                self.store.update(ident,status='generating' if index==0 else 'correcting')
                prompt=image_prompt(req,plan,size,strategy) if index==0 else correction(req,plan,best)
                refs=([original] if original is not None else []) if index==0 else [best_path]+([original] if original is not None else [])
                path=self.provider.image(root/f'image-{index}',prompt,refs,size)
                # Preserve and expose the paid output even if later review fails.
                file_id=self.persist(path,job['owner'])
                attempt={'index':index,'file_id':file_id,'image_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'quality':None,'accepted':False}
                attempts.append(attempt);self.store.update(ident,status='reviewing',attempts=attempts)
                rows=self.ocr(path)
                (path.parent/'ocr.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
                review=self.provider.review(root/f'review-{index}',req,plan,original,path,rows)
                with Image.open(path) as image:canvas=image.size
                audit=quality(plan,review,rows,canvas)
                if req.generation_mode=='text':
                    audit['notice']='纯文生图仅为概念素材，不能证明真实商品外观或参数；自动审核只检查设计符合度与文案，不等于人工验收。'
                (path.parent/'quality.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
                attempt['quality']=audit
                reason='initial_candidate' if best is None else selection_reason(best,audit)
                accepted=reason in ('initial_candidate','improved')
                attempt['accepted']=accepted
                attempt['selection_reason']=reason
                if accepted:
                    best=audit;best_path=path;self.store.update(ident,selected=index)
                self.store.update(ident,attempts=attempts)
                if best['passed']:
                    stop_reason='quality_passed';break
                # Do not keep correcting the same best if a candidate failed to improve.
                if not accepted:
                    stop_reason=reason;break
            self.store.update(ident,status='completed' if best and best['passed'] else 'needs_review',attempts=attempts,
                              stop_reason=stop_reason,outcome_message=OUTCOMES[stop_reason])
        except Exception as e:
            # No provider exception text, headers, keys, or request bodies in API/logs.
            stop_reason='planning_rejected' if isinstance(e,DesignPlanError) else 'execution_failed'
            self.store.update(ident,status='failed_or_uncertain',error=type(e).__name__,attempts=attempts,
                              stop_reason=stop_reason,outcome_message=OUTCOMES[stop_reason])
        finally:
            calls=[]
            for f in sorted(root.glob('*/report.json')):
                try:calls.append({'stage':f.parent.name,**json.loads(f.read_text(encoding='utf-8'))})
                except (OSError,ValueError):pass
            self.store.update(ident,calls=calls,total_api_seconds=round(sum(c.get('elapsed_seconds',0) for c in calls),2),actual_cost=None)
