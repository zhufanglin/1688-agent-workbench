import zipfile
from app.services.document_reader import extract_document

def test_word_and_slides_are_text_not_just_names(tmp_path):
    doc=tmp_path/'a.docx'
    with zipfile.ZipFile(doc,'w') as z:z.writestr('word/document.xml','<document><p><t>包装参数500件</t></p></document>')
    assert '500件' in extract_document(doc)
    slides=tmp_path/'b.pptx'
    with zipfile.ZipFile(slides,'w') as z:
        z.writestr('ppt/slides/slide2.xml','<slide><p><t>第二页</t></p></slide>')
        z.writestr('ppt/slides/slide1.xml','<slide><p><t>第一页</t></p></slide>')
    text=extract_document(slides)
    assert text.index('第一页')<text.index('第二页')

def test_legacy_is_explicit_and_text_readable(tmp_path):
    old=tmp_path/'a.doc';old.write_bytes(b'fake')
    assert '转换' in extract_document(old)
    txt=tmp_path/'a.txt';txt.write_text('真实正文',encoding='utf-8')
    assert '真实正文' in extract_document(txt)

def test_pdf_scan_is_not_claimed_read(tmp_path):
    from pypdf import PdfWriter
    path=tmp_path/'scan.pdf'
    writer=PdfWriter();writer.add_blank_page(width=100,height=100)
    with path.open('wb') as stream:writer.write(stream)
    assert '尚未OCR' in extract_document(path)

def test_fifty_files_reach_attachment_reader(tmp_path):
    from test_agent_api import build_client,create_conversation,FakeGateway
    from app.domain.agent_schemas import AgentMessageRequest
    from app.services.spreadsheet_reader import attachment_context
    assert len(AgentMessageRequest(content='理解资料',model_mode='manual-glm',file_ids=['x']*50).file_ids)==50
    with build_client(tmp_path,FakeGateway()) as client:
        cid=create_conversation(client)
        ids=[]
        for i in range(12):
            result=client.post('/api/files',files={'file':(f'{i}.txt',f'正文编号{i}'.encode(),'text/plain')})
            assert result.status_code==201
            ids.append(result.json()['id'])
        from app.domain.models import Conversation
        with client.app.state.session_factory() as session:
            owner=session.get(Conversation,cid).user_id
            text=attachment_context(session,client.app.state.settings,owner,ids)
            assert all(f'正文编号{i}' in text for i in range(12))
