"""Bounded XLSX text extraction; never evaluates formulas, macros or external links."""
import posixpath
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


def extract_xlsx(path):
    with zipfile.ZipFile(path) as archive:
        if sum(i.file_size for i in archive.infolist())>32*1024*1024:
            raise ValueError('表格解压后过大，请拆分后上传')
        def xml(name):
            raw=archive.read(name)
            if b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:raise ValueError('不支持含XML实体的表格')
            root=ET.fromstring(raw)
            for node in root.iter():node.tag=node.tag.split('}')[-1]
            return root
        shared=[]
        if 'xl/sharedStrings.xml' in archive.namelist():
            shared=[''.join(n.itertext()) for n in xml('xl/sharedStrings.xml').findall('si')]
        rels={r.get('Id'):r.get('Target') for r in xml('xl/_rels/workbook.xml.rels') if r.get('TargetMode')!='External'}
        sheets=xml('xl/workbook.xml').findall('./sheets/sheet')
        lines=['表格提取：最多6个工作表，每表200行、每行30列；合并范围共用左上角的值。公式只读取已保存结果，不重新计算。']
        for sheet in sheets[:6]:
            target=rels.get(sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'))
            if not target:continue
            name=posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/'+target)
            if not name.startswith('xl/'):raise ValueError('工作表路径无效')
            root=xml(name);lines.append('工作表：'+sheet.get('name',''))
            rows=root.findall('./sheetData/row')
            for row in rows[:200]:
                values=[]
                cells=row.findall('c')
                for cell in cells[:30]:
                    value=cell.findtext('v') or ''
                    if cell.get('t')=='s':value=shared[int(value)] if value else ''
                    elif cell.get('t')=='inlineStr':value=''.join(cell.find('is').itertext()) if cell.find('is') is not None else ''
                    if cell.find('f') is not None and not value:value='[公式没有缓存结果]'
                    if value:values.append(f"{cell.get('r')}: {value[:1000]}")
                if values:lines.append(' | '.join(values))
                if len(cells)>30:lines.append('[本行列数已截断]')
            merges=[m.get('ref') for m in root.findall('./mergeCells/mergeCell')]
            if merges:lines.append('合并单元格（共用左上角值）：'+', '.join(merges[:300]))
            if len(rows)>200:lines.append('[本工作表行数已截断]')
        if len(sheets)>6:lines.append('[工作表数量已截断]')
        result='\n'.join(lines)
        return result[:24000]+('\n[内容长度已截断]' if len(result)>24000 else '')


def attachment_context(session, settings, user_id, file_ids):
    from app.api.files import get_file_or_404
    from app.services.file_store import FileStore
    parts=[]
    ids=file_ids or []
    per_file=max(800,min(24000,80000//max(1,len(ids))))
    for ident in ids:
        item=get_file_or_404(session,ident,user_id)
        suffix=Path(item.original_name).suffix.lower()
        try:
            from app.services.document_reader import extract_document
            text=extract_document(FileStore(settings,session).resolve(item))
        except Exception:
            text='[未读取] 文件解析失败，可能损坏、加密、缺少解析组件或超过安全限制。'
        if len(text)>per_file:text=text[:per_file]+'\n[本文件正文因本轮容量限制已截断，请单独发送以读取更多]'
        parts.append(f'文件 {item.original_name}：\n{text}')
    return '\n\n'.join(parts)
