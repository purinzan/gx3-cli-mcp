"""Synthetic LDDB and framed PCode regressions. No customer project data."""
from test_gx3_shared_reach import write_program,build_xref
from gx3cli.trace_gx3_device_dependencies import build_trace
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
from test_gx3_display_fidelity import row, dev
from gx3cli.gx3_arg_decode import row_operations
from gx3cli.gx3_ladder_logic import (positioned_elements, condition_refs_from_logic,
    element_condition_logic, enable_logic_for_output, logic_to_text)
from gx3cli.gx3_native_csv import arguments, frames, mnemonic, instruction_key, drawing_keys
from gx3cli.gx3_topology_conditions import simplify_logic_for_trace
from gx3cli.gx3_trace_state import driver_index, _drivers_for, temporal_predicates
from gx3cli.review_gx3_project import parse_device_occurrences, LadderRow


def test_width():
    for dtype, width in [('A32s', 2), ('A16s', 1)]:
        r = row('<', ['D', 'K'], [dtype]*2, [dev(80010), 'c{s=#:v=1}'], 'ct')
        arg = row_operations(r)[0][0].args[0]
        assert (arg.device, arg.range_len) == ('D80010', width)
    modified = 'M{b='+dev(70202)+':m='+dev(8)+'}'
    r = row('BMOV', ['D','ZR','Zs','K'], ['A16s']*3, [dev(4350),modified,'c{s=#:v=6}'])
    src, dest, index = row_operations(r)[0][0].args
    assert src.range_len == dest.relative_span == 6
    assert dest.access == 'write' and 'Z8 indexed' in dest.detail
    assert index.access == 'read' and index.range_len == 1
    assert positioned_elements(r)[0].devices[1].display == 'ZR70202Z8'


def test_edge():
    for ct, op in [('p','EGP'), ('f','EGF')]:
        data = ('V1:5:2:1:2:1:1:EG:V:Zs:c:M:cb{fg=fg{dim=2x1:es=['
                'e{s=ce{op=ct{op=#:ct='+ct+':as=[as{vt=Abl}]}:args=[M{b='+dev(1200)+
                ':m='+dev(0)+'}]}:pos=0,0}:e{s=ce{op=cl{op=#:ct=a:as=[as{vt=Abl}]}:args=['+
                dev(200)+']}:pos=1,0}]}}')
        r = LadderRow('test', 0, '', '2x1', 0, 1, data, '', [], 'exact')
        logic = enable_logic_for_output(r, positioned_elements(r)[1])
        assert logic_to_text(logic) == '['+op+' V1200Z0]', logic
        assert temporal_predicates([], [], logic)[0]['opcode'] == op
        assert {i['device'] for i in condition_refs_from_logic(logic)} == {'V1200Z0','Z0'}
        assert drawing_keys(r,None)[0] == (op, ('V1200Z0',))


def test_bits():
    data = bytes.fromhex('07 00 01 01 00 ff 07 05 a0 cb 00 05 06 a0 31 80 02 06')
    header, *chunks = frames(data)
    assert (mnemonic(header), arguments(chunks)) == ('LDI', ['SW280.0'])
    raw = 'M{b='+dev(0x280)+':m=c{s=#:v=0}}'
    r = row('b',['SW','Dots'],['Abl'],[raw],'ct')
    assert drawing_keys(r,None) == [instruction_key('LDI',['SW280.0'])]
    writers = []
    for bit in [1,2,None]:
        raw = dev(0x2001)
        if bit is not None:
            raw = 'M{b='+raw+':m=c{s=#:v='+str(bit)+'}}'
        tokens = ['W','Dots'] if bit is not None else ['W']
        writer = row('c',tokens,['Abl'],[raw])
        writer.occurrences = parse_device_occurrences(writer,{})
        writers.append(writer)
        if bit == 1:
            contact = row('a',tokens,['Abl'],[raw],'ct')
            node = element_condition_logic(positioned_elements(contact)[0])
            assert condition_refs_from_logic(node)[0]['device'] == 'W2001.1'
            assert simplify_logic_for_trace(node, {'W2001':object()}).constant_value is None
    assert _drivers_for(driver_index(writers),'W2001.1') == [writers[0],writers[2]]


def test_project_consumers():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/'project'
        compare = row('<',['D','K'],['A32s']*2,[dev(80010),'c{s=#:v=1}'],'ct')
        dest='M{b='+dev(70202)+':m='+dev(8)+'}'
        move = row('BMOV',['D','ZR','Zs','K'],['A16s']*3,[dev(4350),dest,'c{s=#:v=6}'])
        write_program(root, [('_guid/a',compare.data),('_guid/b',move.data)])
        db=build_xref(root,Path(tmp)/'xref.sqlite')
        con=sqlite3.connect(db)
        devices = {r[0] for r in con.execute('select member_device from xref_members')}
        assert {'D80010','D80011','Z8','ZR70202'} <= devices
        assert not {'D80012','ZR70203'} & devices
        con.close()
    with TemporaryDirectory() as tmp:
        root=Path(tmp)/'project'
        def rung(n,bit):
            return ('V1:5:1:1:1:1:4:a:M:c:W:Dots:cb{fg=fg{dim=2x1:es=['
                  'e{s=ce{op=ct{op=#:ct=a:as=[as{vt=Abl}]}:args=['+dev(n)+']}:pos=0,0}:'
                  'e{s=ce{op=cl{op=#:ct=c:as=[as{vt=Abl}]}:args=[M{b='+dev(0x2001)+':m=c{s=#:v='+str(bit)+'}}]}:pos=1,0}]}}')
        write_program(root,[('_guid/a',rung(10,1)),('_guid/b',rung(20,2))])
        for key, expected in [('W2001.1', {'[M10]'}), ('w2001.2', {'[M20]'}),
                              ('W2001', {'[M10]', '[M20]'}), ('W2001.3', set())]:
            trace = build_trace(root, key, 4, 100, True, True)
            assert {r['enable_logic_text'] for r in trace['driver_rows']} == expected


if __name__ == '__main__':
    test_width()
    test_edge()
    test_bits()
    test_project_consumers()
