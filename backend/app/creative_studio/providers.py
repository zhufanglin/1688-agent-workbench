import base64
import io
import json
from PIL import Image,ImageOps
from openai import OpenAI


def data_url(path):
    with Image.open(path) as im:
        pic=ImageOps.exif_transpose(im).convert('RGB');pic.thumbnail((1440,1800))
        b=io.BytesIO();pic.save(b,format='JPEG',quality=92)
    return 'data:image/jpeg;base64,'+base64.b64encode(b.getvalue()).decode()


def usage(result):
    u=getattr(result,'usage',None)
    return u.model_dump() if hasattr(u,'model_dump') else None


class Providers:
    def __init__(self,settings):self.settings=settings

    def json_call(self,prompt,refs):
        content=[{'type':'input_text','text':prompt}]+[{'type':'input_image','image_url':data_url(p)} for p in refs]
        with OpenAI(api_key=self.settings.vision_key,base_url=self.settings.vision_base,timeout=150,max_retries=0) as client:
            result=client.responses.create(model=self.settings.vision_model,input=[{'role':'user','content':content}],max_output_tokens=6000,store=False)
        raw=result.output_text.strip()
        if raw.startswith('```'):raw=raw.split('\n',1)[1].rsplit('```',1)[0].strip()
        return json.loads(raw),usage(result)

    def plan(self,prompt,refs,request):
        instruction=('你是电商视觉设计师。分析参考照片并将以下设计规则转化为一条可直接用于生图的中文提示词。'
            '只输出JSON：{"prompt":"完整提示词","copy":["最终每条文案"],"identity":["需保留的实物细节"]}。'
            # 并入工作台时的改动：原来是「明确构图、摄影质感」—— 那是**请模型自己补**，
            # 结果就是通用套话（"光线明亮均匀柔和""视觉层次分明""背景简洁干净"）被写进提示词。
            # 现在收成"只能取自设计规范与用户明确要求"：这次规划本来就有模板/技能/星河规范可依，
            # 不缺构图与质感的来源，缺的是"不许自己发明"。
            'prompt控制在2200字内。构图、光线、背景、风格与摄影质感**只能取自下方设计规范'
            '与用户明确要求**：用户没写、规范里也没有的通用审美词不得自行添加'
            '（例如"光线明亮均匀柔和"、"视觉层次分明"、"背景简洁干净"、"没有多余杂乱的干扰元素"）。'
            '写清每张参考图角色和完整逐字文案。'
            '未知参数、材质成分、性能和认证不得臆造。不要照搬开源参考中的批量数量、工具调用、未经核实的转化率或平台规则断言。'
            '无字模式copy必须是空数组；指定文案模式逐字保留用户文案，不生成新文案。不要把JSON字段名画入图片。\n'+prompt)
        instruction+='\n当前文案模式：'+request.copy_mode+'；用户指定文案：'+request.copy_text
        attempts=[]
        for attempt in range(2):
            try:
                data,u=self.json_call(instruction,refs)
                attempts.append(u)
                self.validate_plan(data,request)
                return data,{'attempts':attempts} if len(attempts)>1 else u
            except ValueError as error:
                code=str(error) if str(error) in ('设计规划格式无效','文案格式无效','无字规划含叠加文案','规划未逐字保留指定文案') else '设计规划格式无效'
                if attempt:
                    failure=ValueError(code)
                    failure.planning_usage=attempts
                    failure.safe_plan_error=code
                    raise failure from None
                instruction+='\n上次校验失败：'+code+'。请重新输出完整合法JSON，严格遵守当前文案模式及用户指定原文，不改变原需求。'

    @staticmethod
    def validate_plan(data,request):
        if not isinstance(data,dict):raise ValueError('设计规划格式无效')
        if not isinstance(data.get('prompt'),str) or not 10<len(data['prompt'])<14000:raise ValueError('设计规划格式无效')
        if not isinstance(data.get('copy'),list) or not all(isinstance(x,str) and len(x)<500 for x in data['copy']):raise ValueError('文案格式无效')
        if request.copy_mode=='none' and data['copy']:raise ValueError('无字规划含叠加文案')
        if request.copy_mode=='exact':
            norm=lambda x:''.join(x.split())
            if norm(''.join(data['copy']))!=norm(request.copy_text):raise ValueError('规划未逐字保留指定文案')

    def polish(self,brief,refs=()):
        """整理用户写的需求。**有参考图就一起发给模型** —— 这是"贴合"的关键。

        并入工作台时的改动（两轮）：
        第一轮：**换掉那句会请进套话的授权**。原指令是
          「…保留原意、产品、数量、明确文案和限制；**可明确构图、背景、光线与视觉层次**，
            但不得虚构参数、材质、功效、认证、价格或促销。」
        「可明确构图、背景、光线与视觉层次」等于让模型自己去补画面，于是它稳定吐出
          「光线明亮均匀柔和无过曝或过暗区域 / 视觉层次分明 / 背景简洁干净 /
           适配淘宝电商平台的宣传使用场景」这类通用审美词。
        危害不只是啰嗦：这些话会作为「用户需求：」进入最终提示词（**优先级最高的一档**），
        等于**冒充用户的明确要求**；而且"适配淘宝电商平台"是虚构用途（这工具做 1688）。
        改成"只整理、不新增"之后套话没了，但用户反馈**它只是把原话换个说法还回来**。

        第二轮（现在）：口径补成"**每写一句都要能回答从哪来**"——
        允许顺着用户说的方向写细，也允许写参考图上看得见的事实，只是仍不许凭空补画面。
        同时把参考图**真的发过去**：原先 `polish(brief)` 只拿得到文字，看不见商品，
        所谓"贴合用户写的提示词"就无从谈起。
        """
        from .phrasing import polish_instruction, unrequested_visual_clauses
        refs=list(refs or [])
        result,_=self.json_call(polish_instruction(brief,len(refs)),refs)
        text=result.get('prompt')
        if not isinstance(text,str) or not text.strip() or len(text)>3000:raise ValueError('润色结果格式无效')
        text=text.strip()
        # 出口兜底：指令是软约束，模型仍可能加戏。这里**只报告**（加了哪一类），
        # 不改写结果 —— 删词会把句子弄坏，把问题藏起来更糟。
        self.last_unrequested=unrequested_visual_clauses(brief,text,has_references=bool(refs))
        return text

    def generate(self,prompt,refs,size,model_id):
        key,base,model,kind=self.settings.model(model_id)
        with OpenAI(api_key=key,base_url=base,timeout=240,max_retries=0) as client:
            if kind=='openai':
                payload=dict(model=model,prompt=prompt,size=size,n=1,quality='high',output_format='png')
                if refs:
                    images=[(p.name,p.read_bytes(),Image.MIME[Image.open(p).format]) for p in refs]
                    result=client.images.edit(**payload,image=images)
                else:result=client.images.generate(**payload)
            else:
                extra=dict(watermark=False,sequential_image_generation='disabled')
                if refs:extra['image']=['data:'+Image.MIME[Image.open(p).format]+';base64,'+base64.b64encode(p.read_bytes()).decode() for p in refs]
                result=client.images.generate(model=model,prompt=prompt,size=size,n=1,response_format='b64_json',extra_body=extra)
        if not result.data or not result.data[0].b64_json:raise ValueError('接口未返回内嵌图片')
        return base64.b64decode(result.data[0].b64_json),usage(result)

    def review(self,prompt,refs,candidate,copy):
        return self.json_call('检查最后一张生成图，前面的图为原始参考。检查商品轮廓、颜色、五官、部件连接、文字错漏和版式。'
            '不要求复制原背景，不因无关背景物消失而报错。原图未知细节不要假装能确认。'
            '只返回JSON：{"passed":true或false,"issues":["具体问题与修正方法"],"summary":"简短结论"}。'
            '存在不确定商品身份、漏字或乱码时passed=false。这是视觉模型检查，不宣称独立OCR。'
            '\n设计要求：'+prompt+'\n冻结文案：'+json.dumps(copy,ensure_ascii=False),refs+[candidate])
