from copy import deepcopy
import pytest
from admincenter.site_content import ApprovedAsset, preview, change_request
A='a'*64; B='b'*64; C='c'*64
assets=[ApprovedAsset('registry-b65217','image',A,42),ApprovedAsset('setup-b65217','windows-installer',B,120086875)]
draft={'texts':{'title':'Судебный мониторинг'},'screens':{'registry':'registry-b65217'},'news':[{'id':'news-1','date':'2026-12-27','title':'Обновление','body':'Новая версия'}],'windows_download':'setup-b65217'}

def req(action='publish',**kwargs):
    p=preview(draft,assets,C); inputs=dict(expected_live=A,observed_live=A,previewed_revision=p['revision']);inputs.update(kwargs)
    return change_request(action,draft,assets,C,**inputs)

def test_preview_stable_and_bound():
    p=preview(draft,assets,C);assert p==preview(deepcopy(draft),assets,C);assert p['content']['windows_download']['sha256']==B
    assert p['revision']!=preview(draft,assets,A)['revision']
    assert p['revision']!=preview(draft,[assets[0],ApprovedAsset('setup-b65217','windows-installer',A,42)],C)['revision']

def test_publish_intent_not_executed(): assert req()['execution']=='not-executed'

@pytest.mark.parametrize('bad',[dict(observed_live=B),dict(previewed_revision=B),dict(expected_live=B)])
def test_stale_rejected(bad):
    with pytest.raises(ValueError): req(**bad)

def test_billing_revision_validation():
    p=preview(draft,assets,C)
    with pytest.raises(ValueError):change_request('publish',draft,assets,A,expected_live=A,observed_live=A,previewed_revision=p['revision'])

def test_rollback_requires_trusted_history():
    p=preview(draft,assets,C)
    with pytest.raises(ValueError):req('rollback')
    assert req('rollback',previously_published=[p['revision']])['action']=='rollback'
    with pytest.raises(ValueError):req('rollback',previously_published=[p['revision']]*2)

@pytest.mark.parametrize('key,val',[('price',2000),('texts',{'price':'Две тысячи'}),('texts',{'title':'<script>'}),('texts',{'title':'2000 руб.'}),('texts',{'title':'https://unknown.invalid'}),('texts',{'title':'www.unknown.invalid'}),('texts',{'title':'A\u202eB'}),('screens',{'registry':'../secret'}),('screens',{'registry':'setup-b65217'}),('windows_download','registry-b65217'),('windows_download','https://example.invalid/x'),('news',[{'id':'a','date':'2026-02-31','title':'a','body':'b'}])])
def test_invalid_draft(key,val):
    d=deepcopy(draft);d[key]=val
    with pytest.raises(ValueError):preview(d,assets,C)

@pytest.mark.parametrize('catalog',[assets+assets,[assets[0]],[assets[0],ApprovedAsset('setup-b65217','windows-installer',B,True)]])
def test_invalid_asset_catalog(catalog):
    with pytest.raises(ValueError):preview(draft,catalog,C)


def test_asset_kind_requires_exact_string():
    class Kind(str): pass
    with pytest.raises(ValueError):
        preview(draft,[assets[0],ApprovedAsset("setup-b65217",Kind("windows-installer"),B,42)],C)
