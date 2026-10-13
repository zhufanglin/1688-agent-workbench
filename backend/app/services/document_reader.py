"""Read document text only; embedded instructions and objects are never executed."""
import re
import zipfile
from xml.etree import ElementTree as ET


def extract_document(path):
    suffix=path.suffix.lower()
    if suffix=='.xlsx':
        from app.services.spreadsheet_reader import extract_xlsx
        return extract_xlsx(path)
    if suffix=='.xls':
        import xlrd
        book=xlrd.open_workbook(path,on_demand=True)
        try:
            parts=['Excel：最多6张表、每表200行30列；公式使用已保存结果。']
            for sheet in book.sheets()[:6]:
                parts.append(sheet.name)
                parts.extend(' | '.join(str(v) for v in sheet.row_values(r)[:30]) for r in range(min(sheet.nrows,200)))
                if sheet.nrows>200 or sheet.ncols>30:parts.append('[已截断]')
            return '\n'.join(parts)
        finally:book.release_resources()
    if suffix in {'.doc','.ppt'}:return '[未读取] 旧版Office需要转换器，请转换为.docx或.pptx后上传。'
    if suffix in {'.txt','.md','.csv','.tsv','.json'}:
        raw=path.read_bytes()[:200000]
        for encoding in ('utf-8-sig','gb18030'):
            try:return raw.decode(encoding)+ ('\n[文件字节已截断]' if path.stat().st_size>200000 else '')
            except UnicodeDecodeError:pass
        return '[未读取] 文本编码无法识别，请另存为UTF-8。'
    if suffix=='.pdf':
        from pypdf import PdfReader
        reader=PdfReader(path)
        if reader.is_encrypted:return '[未读取] PDF已加密，请上传解密副本。'
        parts=[]
        for i,page in enumerate(reader.pages[:40],1):
            text=page.extract_text() or ''
            parts.append(f'第{i}页：'+(text if text.strip() else '[未提取到文字，可能为扫描页；尚未OCR]'))
        if len(reader.pages)>40:parts.append('[超过40页，已截断]')
        return '\n'.join(parts)
    if suffix in {'.docx','.pptx'}:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist())>32*1024*1024:raise ValueError('解压内容过大')
            names=(['word/document.xml'] if suffix=='.docx' else sorted((n for n in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml',n)),key=lambda n:int(re.search(r'slide(\d+)',n)[1])))
            parts=['仅提取正文/幻灯片文字；嵌入图片、图表、批注及页眉页脚尚未解读。']
            for name in names[:60]:
                raw=z.read(name)
                if b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:raise ValueError('不允许XML实体')
                root=ET.fromstring(raw)
                parts.append(name+':\n'+'\n'.join(n.text or '' for n in root.iter() if n.tag.split('}')[-1]=='t'))
            if len(names)>60:parts.append('[超过60页，已截断]')
            return '\n'.join(parts)
    return '[未读取正文] 此文件类型尚未接入文字解析；图片需视觉分析，压缩包尚未解包。'
