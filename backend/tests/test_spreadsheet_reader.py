import io,zipfile
from app.services.spreadsheet_reader import extract_xlsx

def test_shared_strings_and_merged_parameters(tmp_path):
    path=tmp_path/'table.xlsx'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="参数" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/sharedStrings.xml','<sst><si><t>礼盒</t></si></sst>')
        z.writestr('xl/worksheets/sheet1.xml','<worksheet><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="B1"><v>500</v></c></row><row><c r="B2"><v>1000</v></c></row></sheetData><mergeCells><mergeCell ref="A1:A2"/></mergeCells></worksheet>')
    result=extract_xlsx(path)
    assert '礼盒' in result and '500' in result and '1000' in result
    assert 'A1:A2' in result and '参数' in result
    # Exercise upload -> persisted message -> real extraction -> model input.
    from test_agent_api import build_client,create_conversation,FakeGateway
    gateway=FakeGateway({'scenario':'manufacturing','goal':'理解表格','entities':{},'missing_fields':[],'suggested_skill':None},'表格包含礼盒起订量。')
    with build_client(tmp_path,gateway) as client:
        cid=create_conversation(client)
        uploaded=client.post('/api/files',files={'file':('table.xlsx',path.read_bytes(),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})
        assert uploaded.status_code==201
        response=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'理解这个表格','file_ids':[uploaded.json()['id']],'model_mode':'manual-glm'})
        assert response.status_code==200
        assert response.json()['user']['content']['text']=='理解这个表格'
        for request in gateway.requests:
            assert '500' in request.model_dump_json() and 'A1:A2' in request.model_dump_json()
        assert gateway.requests
