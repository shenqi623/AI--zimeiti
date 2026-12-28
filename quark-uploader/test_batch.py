from tempfile import TemporaryDirectory
from unittest.mock import patch
from pathlib import Path
import batch


def test_batch():
    folders=[]
    remote=[]
    shares=[]
    state={}
    def call(action,*args):
        if action=='upload':
            assert args[-1]=='day-id'
            remote.append(dict(filename=Path(args[0]).name,fid=str(len(remote)),file_type='0'))
        else:
            assert action=='share' and args[-4:]==('--url-type','2','--expired-type','1')
            shares.append(args[0])
            return dict(share_url='https://pan.quark.cn/s/'+args[0],passcode='abcd')
    with TemporaryDirectory() as d, patch.object(batch,'call',call), patch.object(batch,'browse',lambda fid:remote), patch.object(batch,'inventory',lambda fid:{'a.txt':1}):
        for name in ('A','B'):
            f=Path(d)/name
            f.mkdir()
            (f/'a.txt').write_bytes(b'x')
            folders.append(f)
        def run(f):
            return batch.process(f,state,lambda:None,True,"day-id")
        assert [run(f) for f in folders]==['SHARED']*2
        assert [run(f) for f in folders]==['REUSED']*2
        assert len(remote)==len(set(shares))==2
        assert batch.process(f,{},lambda:None,True,"day-id")=='SKIP_EXISTING'
        (f/'a.txt').write_bytes(b'y')
        assert run(f)=='REVIEW_CHANGED'
        assert len(shares)==2

def test_day():
    import pytest
    rows=[]
    def create(*args):
        assert args==('create-folder','--dir-path','2026-12-26','--parent-fid',batch.DEST)
        rows.append(dict(filename=args[2],fid='day-id',file_type='0'))
    with patch.object(batch,'browse',lambda fid:rows),patch.object(batch,'call',create):
        assert batch.date_folder('2026-12-26',False) is None
        assert not rows
        for i in range(2):
            assert batch.date_folder('2026-12-26',True)=='day-id'
        assert len(rows)==1
        rows.append(rows[0])
        with pytest.raises(RuntimeError):
            batch.date_folder('2026-12-26',True)


def test_delayed_folder_listing():
    day = '2026-12-28'
    row = dict(filename=day, fid='new', file_type='0')
    with patch.object(batch, 'browse', side_effect=[[], [], [], [row]]), patch.object(batch, 'call', return_value={'data':{'fid':'new'}}) as create, patch.object(batch.time, 'sleep'):
        assert batch.date_folder(day, True) == 'new'
        create.assert_called_once()


def test_duplicate_dates_block_creation():
    import pytest
    day = '2026-12-28'
    row = dict(filename=day, fid='new', file_type='0')
    with patch.object(batch, 'browse', return_value=[row, row]), patch.object(batch, 'call') as create:
        with pytest.raises(RuntimeError, match='2 matches'):
            batch.date_folder(day, True)
        create.assert_not_called()
