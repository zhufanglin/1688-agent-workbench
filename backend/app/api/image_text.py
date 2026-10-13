from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text
from app.api.images import get_image_for_user
from app.services.text_quality import TextContract
from app.services.image_text_review import review_image

router=APIRouter()


@router.post('/images/{image_call_id}/text-review')
def review(image_call_id:str,contract:TextContract,request:Request):
    with request.app.state.session_factory() as session:
        if session.bind.dialect.name=='sqlite':session.execute(text('BEGIN IMMEDIATE'))
        call=get_image_for_user(session,image_call_id,request.state.user_id)
        if not call or not call.output_file_id:raise HTTPException(404,'图片不存在')
        report=review_image(call,contract,request.app.state.settings,session,request.state.user_id)
        session.commit()
        return report


@router.get('/images/{image_call_id}/text-review')
def read(image_call_id:str,request:Request):
    with request.app.state.session_factory() as session:
        call=get_image_for_user(session,image_call_id,request.state.user_id)
        if not call:raise HTTPException(404,'图片不存在')
        return (call.usage_json or {}).get('text_quality',{'status':'not_checked'})
