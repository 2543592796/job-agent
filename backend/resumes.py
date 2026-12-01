import io
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from pypdf import PdfReader


def normalize(text):
    return unicodedata.normalize('NFKC', text).casefold().strip()


def vector(text):
    counts = Counter(re.findall(r'[a-z0-9][a-z0-9+#.]*', normalize(text)))
    for run in re.findall(r'[\u3400-\u9fff]+', normalize(text)):
        counts.update(run[i:i + 2] for i in range(len(run) - 1))
    size = math.sqrt(sum(value * value for value in counts.values()))
    return {token: count / size for token, count in counts.items()}


def similarity(left, right):
    return sum(weight * right.get(token, 0) for token, weight in left.items())


def read_resume(filename, content):
    stream = io.BytesIO(content)
    kind = Path(filename).suffix.lower()
    if kind == '.pdf':
        reader = PdfReader(stream)
        if reader.is_encrypted or len(reader.pages) > 20:
            raise ValueError('请上传未加密且最多 20 页的 PDF')
        raw = '\n'.join(page.extract_text() or '' for page in reader.pages)
    elif kind == '.docx':
        with ZipFile(stream) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 20_000_000:
                raise ValueError('Word 文件解压后过大，请精简后重试')
        document = Document(stream)
        paragraphs = [p.text for p in document.paragraphs]
        table_rows = [' | '.join(cell.text for cell in row.cells)
                      for table in document.tables for row in table.rows]
        raw = '\n'.join([*paragraphs, *table_rows])
    elif kind in {'.txt', '.md'}:
        try:
            raw = content.decode('utf-8-sig')
        except UnicodeDecodeError as exc:
            raise ValueError('请用 UTF-8 编码保存简历文本') from exc
    else:
        raise ValueError('支持 PDF、DOCX、TXT 和 Markdown 文件')
    return index_resume(raw)


def redact(raw):
    raw = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[邮箱已隐藏]', raw)
    raw = re.sub(r'(?<!\d)\d{17}[\dXx]|(?<!\d)\d{15}(?!\d)', '[证件号已隐藏]', raw)
    raw = re.sub(r'(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d){8}(?!\d)', '[手机号已隐藏]', raw)
    return re.sub(r'(?m)^\s*(?:姓名|Name)\s*[：:][^\n|]+', '[姓名已隐藏]', raw, flags=re.I)


def index_resume(raw):
    raw = redact(raw)
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if sum(map(len, lines)) < 15 or not vector(raw):
        raise ValueError('没有提取到可用文字。扫描件请先转为可复制文本，或直接粘贴简历。')
    text = '\n'.join(lines)[:26_000]
    chunks = []
    for line in text.splitlines():
        for start in range(0, len(line), 240):
            snippet = line[max(0, start - 30):start + 240]
            chunks.append({'text': snippet, 'vector': vector(snippet)})
        if len(chunks) >= 300:
            break

    hints = {}
    for field, pattern in {
        'degree': r'(?:学历|学位)\s*[:：]\s*(大专|本科|硕士|博士)',
        'major': r'专业\s*[:：]\s*([^\n|，,。；;]{2,36})',
        'graduation_year': r'(?:(?:预计|毕业年份?)[：:]?\s*)(20\d{2})\s*(?:年|届|\b)',
        'experience_years': r'(?:工作经验|工作年限)\s*[:：]\s*(\d{1,2})\s*年',
    }.items():
        match = re.search(pattern, text)
        if match:
            hints[field] = {'value': match[1].strip(), 'text': match[0].strip()}
    label = r'(?:求职意向|求职目标|目标岗位|应聘岗位|意向岗位|意向职位|目标方向)'
    intent = (re.search(rf'{label}[^\S\n]*[:：|][^\S\n]*([^\n]{{0,180}})', text)
              or re.search(rf'(?m)^[ #*|·•-]*{label}[^\S\n]*([^\n]{{0,180}})', text))
    intent_excerpt = ''
    if intent:
        intent_excerpt = intent.group(1).strip(' *|')
        if not intent_excerpt:
            next_line = text[intent.end():].lstrip('\n').split('\n', 1)[0]
            if not re.match(r'^(?:学历|专业|教育|经历|工作|姓名|联系方式|项目|技能)', next_line):
                intent_excerpt = next_line[:180]
    return {'chunks': chunks[:300], 'hints': hints, 'intent_excerpt': intent_excerpt}


def evidence(chunks, query, count=2):
    ranked = sorted(((similarity(query, chunk['vector']), chunk['text']) for chunk in chunks), reverse=True)
    return [(score, text) for score, text in ranked[:count] if score > 0]
