"""Preserve untouched OOXML parts around the Artifact Tool-authored sheet."""
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import xml.etree.ElementTree as ET

source = Path(r'C:\Users\theek\Downloads\FYP Journal.xlsx')
output = Path(__file__).parent / 'FYP Journal - Theekshana - Revised.xlsx'
main = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
ET.register_namespace('', main)
ET.register_namespace('r', rel)
q = lambda name: '{' + main + '}' + name

with ZipFile(source) as original, ZipFile(output) as authored:
    old = ET.fromstring(original.read('xl/styles.xml'))
    new = ET.fromstring(authored.read('xl/styles.xml'))
    offsets = {}
    for section in ('fonts', 'fills', 'borders', 'dxfs'):
        target = old.find(q(section))
        offsets[section] = len(target)
        authored_section = new.find(q(section))
        for item in (authored_section if authored_section is not None else []):
            target.append(deepcopy(item))
        target.set('count', str(len(target)))
    numfmts = old.find(q('numFmts'))
    next_id = max([163] + [int(e.get('numFmtId')) for e in numfmts]) + 1
    number_map = {}
    for item in new.find(q('numFmts')):
        number_map[int(item.get('numFmtId'))] = next_id
        clone = deepcopy(item)
        clone.set('numFmtId', str(next_id))
        numfmts.append(clone)
        next_id += 1
    numfmts.set('count', str(len(numfmts)))
    xfs = old.find(q('cellXfs'))
    style_offset = len(xfs)
    for item in new.find(q('cellXfs')):
        clone = deepcopy(item)
        for attr, section in [('fontId', 'fonts'), ('fillId', 'fills'), ('borderId', 'borders')]:
            clone.set(attr, str(int(clone.get(attr, '0')) + offsets[section]))
        nf = int(clone.get('numFmtId', '0'))
        clone.set('numFmtId', str(number_map.get(nf, nf)))
        clone.set('xfId', '0')
        xfs.append(clone)
    xfs.set('count', str(len(xfs)))

    sheet_path = 'xl/worksheets/sheet2.xml'
    sheet = ET.fromstring(authored.read(sheet_path))
    strings = []
    if 'xl/sharedStrings.xml' in authored.namelist():
        strings = list(ET.fromstring(authored.read('xl/sharedStrings.xml')))
    for cell in sheet.iter(q('c')):
        cell.set('s', str(int(cell.get('s', '0')) + style_offset))
        if cell.get('t') == 's':
            value = cell.find(q('v'))
            string = deepcopy(strings[int(value.text)])
            string.tag = q('is')
            cell.remove(value)
            cell.append(string)
            cell.set('t', 'inlineStr')
    for row in sheet.iter(q('row')):
        if 's' in row.attrib:
            row.set('s', str(int(row.get('s')) + style_offset))
    for col in sheet.iter(q('col')):
        if 'style' in col.attrib:
            col.set('style', str(int(col.get('style')) + style_offset))
    for rule in sheet.iter(q('cfRule')):
        if 'dxfId' in rule.attrib:
            rule.set('dxfId', str(int(rule.get('dxfId')) + offsets['dxfs']))
    original_sheet = ET.fromstring(original.read(sheet_path))
    properties = original_sheet.find(q('sheetPr'))
    if properties is not None:
        sheet.insert(0, deepcopy(properties))
    drawing = original_sheet.find(q('drawing'))
    if drawing is not None:
        sheet.append(deepcopy(drawing))

    changed = {
        'xl/styles.xml': ET.tostring(old, encoding='utf-8', xml_declaration=True),
        sheet_path: ET.tostring(sheet, encoding='utf-8', xml_declaration=True),
    }
    temporary = output.with_suffix('.xlsx.tmp')
    with ZipFile(temporary, 'w', ZIP_DEFLATED) as result:
        for item in original.infolist():
            result.writestr(item, changed.get(item.filename, original.read(item.filename)))

with ZipFile(source) as original, ZipFile(temporary) as result:
    assert set(original.namelist()) == set(result.namelist())
    for name in original.namelist():
        if name not in changed:
            assert original.read(name) == result.read(name), name
    final_styles = ET.fromstring(result.read('xl/styles.xml'))
    original_styles = ET.fromstring(original.read('xl/styles.xml'))
    for section in original_styles:
        for i, item in enumerate(section):
            assert ET.tostring(item) == ET.tostring(final_styles.find(section.tag)[i]), section.tag
    assert result.testzip() is None
temporary.replace(output)
print('Preserved every original archive part except the requested sheet and appended styles.')
print('Original style definitions, unrelated sheets, drawings and workbook settings are unchanged.')
