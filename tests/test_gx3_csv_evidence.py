"""Exercise analysis-only recovery against synthetic LDDB and PCode."""
from pathlib import Path
import json
import sqlite3
import tempfile

from test_gx3_native_csv import make_fixture, rejected
from test_gx3_csv_export import read
from gx3cli.gx3_csv_export import export_csv


def test_unknown_id():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root, _, _ = make_fixture(work)
        pc = root/'ConvertData'/'1'/'PouPCode.pcode'
        pc.write_bytes(pc.read_bytes().replace(bytes.fromhex('0700010000ff07'),
                                                bytes.fromhex('077f010000ff07'), 1))
        out = work/'analysis'
        report = export_csv(root, out, kind='ladder', format='analysis')
        assert report['status'] == 'partial'
        header, entry = read(out/'unknown_instructions.csv')
        evidence = dict(zip(header, entry))
        assert evidence['instruction_id'] == '7f/00'
        assert json.loads(evidence['operands_json']) == ['M1']
        assert json.loads(evidence['candidates_json'])[0]['name'] == 'CONTACT_A'
        rejected(lambda: export_csv(root, work/'native', kind='ladder'), 'unsupported instruction ID')
        assert not (work/'native').exists()


def test_annotations():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root, _, _ = make_fixture(work)
        con = sqlite3.connect(root/'001_LDDB.db')
        with con:
            con.execute('UPDATE LadderBlocks SET data=data || ? WHERE blocktype=0',
                        (':p{s=d{s=#:a=27:vt=nn}:pos=0,2}\nD21 := D20;\n',))
        con.close()
        out = work/'analysis'
        report = export_csv(root, out, kind='ladder', format='analysis')
        assert report['status'] == 'partial'
        assert read(out/'pointers.csv')[1][-2:] == ['2', 'P27']
        header, entry = read(out/'inline_st.csv')
        item = dict(zip(header, entry))
        assert item['text'] == 'D21 := D20;'
        assert sorted(json.loads(item['references_json'])) == [['D20','read'],['D21','write']]
        assert not (out/'unknown_instructions.csv').exists()
        rejected(lambda: export_csv(root, work/'native', kind='ladder'), 'pointer definitions differ')


def test_native_sw_bit():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root, _, _ = make_fixture(work)
        drawing = ('V1:5:1:2:4:1:1:b:SW:Dots:c:Y:cb{fg=fg{dim=2x1:es=['
                   'e{s=ce{op=ct{op=#:ct=a:as=[as{vt=Abl}]}:args=['
                   'M{b=d{s=#:a=640:vt=nn}:m=c{s=#:v=0}}]}:pos=0,0}:'
                   'e{s=ce{op=cl{op=#:ct=c:as=[as{vt=Abl}]}:args=['
                   'd{s=#:a=16:vt=nn}]}:pos=1,0}]}}')
        con = sqlite3.connect(root/'001_LDDB.db')
        with con:
            con.execute('UPDATE LadderBlocks SET data=?, rowsize=1 WHERE blocktype=0', (drawing,))
        con.close()
        con = sqlite3.connect(root/'1_StepInfo.db')
        with con:
            con.execute('DELETE FROM T_Step WHERE Pos=2048 AND MilID>=2')
            con.execute('UPDATE T_Block SET StepSize=2 WHERE Pos=2048')
        con.close()
        path = root/'ConvertData'/'1'/'PouPCode.pcode'
        data = path.read_bytes()
        start = int.from_bytes(data[:4], 'little')
        end = start + int.from_bytes(data[start:start+4], 'little')
        payload = bytes.fromhex('0700010100ff07 05a0cb0005 06a031800206 0702010000ff07 05a0111005')
        path.write_bytes(data[:start] + (21+len(payload)).to_bytes(4,'little') +
                         data[start+4:start+21] + payload + data[end:])
        export_csv(root, work/'native', kind='ladder')
        output = read(work/'native'/'ladder_0001.csv')
        assert [r[2:4] for r in output[4:]] == [['LDI','SW280.0'],['OUT','Y10'],['END','']]


if __name__ == '__main__':
    test_unknown_id()
    test_annotations()
    test_native_sw_bit()
