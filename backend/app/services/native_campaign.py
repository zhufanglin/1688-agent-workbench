"""Complete native campaign output; local OCR observes but never edits."""
from app.services.text_quality import recognize,normalized

def campaign_copy(name,points):
    return list(dict.fromkeys([name]+[line.strip() for line in points.splitlines() if line.strip()]+['商品细节','日常相伴']))

def inspect_copy(source,copy,reader=recognize):
    report={'version':3,'mode':'native-read-only','status':'needs_review','repair_passes':0,'paid_calls':0,
            'packaging_status':'unverified','regions':[],
            'scope':'整页OCR只检查指定文案是否被识别，不检查具体位置或包装准确性；未修改图片'}
    try:
        observations=reader(source)
        report['observations']=[{'text':text,'confidence':float(confidence)} for text,confidence in observations]
        readable=normalized(''.join(text for text,confidence in observations if confidence>=.90))
        for i,expected in enumerate(copy):
            seen=normalized(expected) in readable
            report['regions'].append({'id':f'copy-{i}','repaired':False,
                'before':{'expected':expected,'observed':expected if seen else ''},
                'after':{'expected':expected,'observed':expected if seen else '', 'status':'match' if seen else 'missing'}})
        if report['regions'] and all(r['after']['status']=='match' for r in report['regions']):report['status']='marketing_verified'
    except Exception:
        report['status']='unavailable';report['error']='整页文字识别未完成，原图保持不变'
    return report
