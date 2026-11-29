"""Read this workbook's indented binary pedigree without changing the source."""
import io
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def parse_workbook(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(i.file_size for i in archive.infolist()) > 20_000_000:
            raise ValueError('展開後のExcelが大きすぎます。')
        strings = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            strings = [''.join(x.itertext()) for x in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
        root = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        cells = {}
        for c in root.findall('.//s:sheetData/s:row/s:c', NS):
            v = c.find('s:v', NS)
            value = v.text if v is not None else ''
            if c.get('t') == 's':
                value = strings[int(value)] if value else ''
            elif c.get('t') == 'inlineStr':
                value = ''.join(c.find('s:is', NS).itertext())
            if value:
                match = re.fullmatch(r'([A-Z]+)(\d+)', c.get('r', ''))
                col = 0
                for char in match[1]:
                    col = col * 26 + ord(char) - 64
                cells[(int(match[2]), col)] = str(value).strip()
    horses, conflicts, consumed = {}, [], set()

    def walk(row, col, end):
        name = cells[(row, col)]
        consumed.add((row, col))
        horse = horses.setdefault(name, {'name': name, 'sire': None, 'dam': None, 'featured': False})
        children = sorted(r for r, c in cells if c == col + 1 and row <= r < end)
        if children:
            if len(children) != 2 or children[0] != row:
                raise ValueError(f'{name}: 父母の配置を判定できません。元の血統図形式を確認してください。')
            sire = walk(children[0], col + 1, children[1])
            dam = walk(children[1], col + 1, end)
            for field, parent in [('sire', sire), ('dam', dam)]:
                if horse[field] and horse[field] != parent:
                    conflicts.append(f'{name}: {field} が {horse[field]} と {parent} で不一致')
                horse[field] = parent
        return name

    starts = sorted(r for r, c in cells if c == 1)
    for index, row in enumerate(starts):
        name = walk(row, 1, starts[index + 1] if index + 1 < len(starts) else 1000000)
        horses[name]['featured'] = True
    if not starts or set(cells) != consumed:
        raise ValueError('読み取れないセルがあります。このExcelの血統図形式に対応していません。')
    for horse in horses.values():
        horse['sex'] = '不明'
    for horse in horses.values():
        for field, sex in [('sire', '牡'), ('dam', '牝')]:
            if horse[field]:
                parent = horses[horse[field]]
                if parent['sex'] not in ('不明', sex):
                    conflicts.append(f'{parent["name"]}: 父と母の両方に登場しています')
                parent['sex'] = sex
    return {'horses': list(horses.values()), 'conflicts': conflicts, 'cells': len(cells), 'roots': len(starts)}
