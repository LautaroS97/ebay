import json
import time
from dataclasses import replace
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.config import Settings, ROOT
from app.main import app
from app.parser import inspect_html
from app.probes import fetch_fixed, response_state
from app.store import Store
from app.suite import Runner

MANIFEST = json.loads((ROOT/'fixtures/manifest.json').read_text())
TOKEN = 'local-test-only-secret-1234567890'
AUTH = {'Authorization':'Bearer '+TOKEN}

@pytest.mark.parametrize('case',MANIFEST,ids=[c['id'] for c in MANIFEST])
def test_fixture(case):
    r=inspect_html((ROOT/'fixtures'/case['file']).read_text(), simulated=True)
    assert r['availability']['status']==case['expected']
    assert r['simulated'] is True
    assert r['shipping']['eligible'] is None
    assert r['description_complete'] is None


def test_og_fallback_not_available():
    r=inspect_html('<meta property="og:title" content="Coin"><meta property="og:image" content="https://example.com/coin.png"><meta property="product:price:amount" content="12.00">')
    assert r['title']=='Coin' and r['price']['amount']=='12.00'
    assert r['availability']['status']=='UNKNOWN'

@pytest.mark.parametrize('code,state',[(403,'ACCESS_DENIED'),(429,'RATE_LIMITED'),(404,'NOT_FOUND'),(302,'REDIRECT'),(200,'HTTP_OK'),(500,'HTTP_ERROR')])
def test_http(code,state):
    assert response_state(code)==state


def test_no_redirect_or_auth():
    calls=[]
    def mock(request):
        calls.append(request)
        return httpx.Response(302,headers={'location':'https://example.org/'})
    r=fetch_fixed('https://www.ebay.com/itm/123456789012',listing_id='123456789012',transport=httpx.MockTransport(mock))
    assert r['state']=='REDIRECT' and len(calls)==1
    assert 'authorization' not in calls[0].headers and 'cookie' not in calls[0].headers
    with pytest.raises(ValueError): fetch_fixed('http://localhost/')


def wait_report(client, endpoint='/api/runs/latest'):
    for _ in range(150):
        response=client.get(endpoint,headers=AUTH)
        if response.status_code==200 and response.json()['status']!='running':
            return response.json()
        time.sleep(.02)
    pytest.fail('Suite did not finish')


def test_startup_and_curl_equivalent(tmp_path,monkeypatch):
    for name,value in {'LAB_DATA_DIR':str(tmp_path),'LAB_TOKEN':TOKEN,'LAB_AUTORUN':'true','LAB_NETWORK_DIAGNOSTICS':'false','LAB_ENABLE_EBAY_LIVE':'false'}.items(): monkeypatch.setenv(name,value)
    def forbidden(*args,**kwargs):
        pytest.fail('External network request in offline mode')
    # mock transport remains allowed; assert no real external network in disabled mode
    monkeypatch.setattr('app.suite.dns_ebay',forbidden)
    original=fetch_fixed
    monkeypatch.setattr('app.suite.fetch_fixed',lambda url,**kw: original(url,**kw) if kw.get('transport') else forbidden())
    with TestClient(app) as client:
        assert client.get('/health').status_code==200
        assert client.get('/api/runs/latest').status_code==401
        first=wait_report(client)
        assert first['trigger']=='startup'
        assert first['summary']=={'PASS':16,'SKIPPED':8}
        assert first['status']=='completed_with_skips'
        second=client.post('/api/runs',headers=AUTH)
        assert second.status_code==202
        second_report=wait_report(client,second.json()['report_url'])
        assert second_report['trigger']=='manual' and second_report['run_id']!=first['run_id']
        assert len(client.get('/api/runs',headers=AUTH).json()['runs'])==2
        html=(ROOT/'fixtures/active.html').read_text()
        r=client.post('/api/inspect',headers={**AUTH,'Content-Type':'text/html'},content=html)
        assert r.status_code==200 and r.json()['diagnostics']['verified_live'] is False
        assert client.post('/api/inspect',headers={**AUTH,'Content-Type':'application/json'},content='{}').status_code==415
        assert client.post('/api/inspect',headers={**AUTH,'Content-Type':'text/html'},content='x'*2000001).status_code==413
        assert client.get('/').status_code==200


def test_gate(tmp_path,monkeypatch):
    monkeypatch.setenv('LAB_EBAY_LISTING_IDS','123456789012')
    monkeypatch.setenv('LAB_ENABLE_EBAY_LIVE','true')
    monkeypatch.delenv('LAB_EBAY_PERMISSION_REF',raising=False)
    assert not Settings.from_env().live_allowed
    monkeypatch.setenv('LAB_EBAY_PERMISSION_REF','test-only-mocked-approval')
    assert Settings.from_env().live_allowed
    monkeypatch.setenv('LAB_EBAY_LISTING_IDS','123456789012,123456789013,123456789014,123456789015')
    assert not Settings.from_env().live_allowed


def test_stop_after_block(tmp_path,monkeypatch):
    cfg=replace(Settings.from_env(),data_dir=tmp_path,network=False,live_enabled=True,permission_ref='mock-only',listing_ids=('123456789012','123456789013'),live_config_error=None)
    store=Store(tmp_path); runner=Runner(cfg,store); calls=[]
    def fake(url,**kw):
        if kw.get('transport'): return fetch_fixed(url,**kw)
        calls.append(url)
        return {'state':'ACCESS_DENIED','http_status':403}
    monkeypatch.setattr('app.suite.fetch_fixed',fake)
    run_id,_=runner.start('test')
    for _ in range(150):
        report=store.get(run_id)
        if report['status']!='running': break
        time.sleep(.02)
    assert report['status']=='completed_with_skips' and len(calls)==1
    live=[x for x in report['tests'] if x['mode']=='live-ebay']
    assert [x['outcome'] for x in live]==['OBSERVED','SKIPPED']


def test_inventory_and_numismatics():
    product={'@type':'Product','name':'Test coin','material':'Silver','additionalProperty':[{'name':'Year','value':1921},{'name':'Grade','value':'MS 63'}], 'offers':{'@type':'Offer','price':'85.00','priceCurrency':'USD','availability':'https://schema.org/InStock','inventoryLevel':{'value':0}}}
    html=f'<script type="application/ld+json">{json.dumps(product)}</script><button>Buy It Now</button>'
    result=inspect_html(html,simulated=True)
    assert result['availability']['quantity']==0 and result['availability']['status']=='UNKNOWN'
    assert result['numismatics']['year']=='1921' and result['numismatics']['material']=='Silver'
    assert result['numismatics']['grade']=='MS 63'


def test_invalid_image_url():
    result=inspect_html('<meta property="og:image" content="https://[invalid">')
    assert result['images']==[]
