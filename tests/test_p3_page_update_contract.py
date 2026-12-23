import pytest
from engine.integration.page_update_contract import PageUpdateAdapter, PageUpdateContractError

def test_adapter_fails_closed_until_p2_contract_exists():
    class TM: wal=object()
    class BP: pass
    with pytest.raises(PageUpdateContractError,match="not available"):
        PageUpdateAdapter(TM(),BP()).apply(type("Tx",(),{"txid":1})(),1,2,lambda p:None)

def test_adapter_delegates_to_p2_contract():
    calls=[]
    class TM: wal="wal"
    class BP:
        def apply_page_update(self,*args): calls.append(args); return 99
    tx=type("Tx",(),{"txid":3})()
    fn=lambda p:None
    assert PageUpdateAdapter(TM(),BP()).apply(tx,4,5,fn)==99
    assert calls==[(3,4,5,fn,"wal")]
