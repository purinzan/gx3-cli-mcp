import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from gx3cli import gx3_cli as cli, gx3_trace_state as trace
from gx3cli import gx3_mcp_fs_guard as guard

class Reviews(unittest.TestCase):
    def test_root_scope(self):
        for fail in (False, True):
            with patch.dict(os.environ, {'GX3_MCP_SANDBOX_ROOT':'sandbox', cli.ROOT_ENV:'old'}, clear=True), patch.object(guard,'guard_installed',return_value=True):
                before = dict(os.environ)
                def dispatch(*args):
                    self.assertEqual(os.environ[cli.ROOT_ENV], 'selected')
                    self.assertEqual(os.environ[cli.LEGACY_ROOT_ENV], 'selected')
                    if fail: raise RuntimeError('test')
                    return 0
                with patch.object(cli,'run_module_in_process',side_effect=dispatch):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError,'test'): cli.run_python_script('gx3_index_lite.py', [], root='selected')
                    else: self.assertEqual(cli.run_python_script('gx3_index_lite.py', [], root='selected'),0)
                self.assertEqual(dict(os.environ),before)
    def test_guard_required(self):
        with patch.dict(os.environ, {'GX3_MCP_SANDBOX_ROOT':'sandbox'}), patch.object(guard,'guard_installed',return_value=False), patch.object(cli,'run_module_in_process') as dispatch:
            with self.assertRaisesRegex(RuntimeError,'guard'): cli.run_python_script('gx3_index_lite.py', [], root='selected')
            dispatch.assert_not_called()
    def test_bit_metadata(self):
        kind, number = trace.parse_device('W2001')
        ref = {'device':'W2001.1','device_type':kind,'number':number,'role':'a','required_state':'ON'}
        row = SimpleNamespace(lddb='test',pos=0,block_id='1',title='',parse_status='ok')
        area = trace.RefreshArea('1','CC-Link','RW','receive','W','W2000','W200F',0x2000,0x200F,'RJ71','1','0','2')
        comments = {(kind,number):trace.CommentInfo(exists=True,english='Remote status',all_text='Remote status')}
        def record(drivers): return trace.logic_condition_record(ref,comments,drivers,'M100',row,[area],[])
        result = record({'W2001.2':[row]})
        self.assertEqual(result['device'],'W2001.1')
        self.assertEqual(result['source_kind'],'network_or_link_data')
        self.assertIn('Remote status',result['comment'])
        self.assertEqual(result['refresh_unit_name'],'RJ71')
        self.assertFalse(result['has_driver'])
        self.assertTrue(record({'W2001':[row]})['has_driver'])

if __name__ == '__main__': unittest.main()
