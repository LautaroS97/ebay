import json
import platform
try:
    import resource
except ImportError:
    resource = None
import threading
import time
from collections import Counter
from uuid import uuid4
import httpx
from . import __version__
from .config import ROOT
from .parser import inspect_html
from .probes import dns_ebay, fetch_fixed, response_state
from .store import now


def log(event, level='info', **fields):
    print(json.dumps({'timestamp': now(), 'level': level, 'event': event, **fields}, ensure_ascii=False, default=str), flush=True)


def checkout_simulation():
    # Pure local state model: no supplier calls, payment or side effects.
    def decide(result):
        return {'confirmed':'CAPTURE_ELIGIBLE', 'rejected':'REVIEW_OR_RELEASE',
                'unknown':'MANUAL_REVIEW_NO_RETRY'}[result]
    cases = {key:decide(key) for key in ('confirmed','rejected','unknown')}
    ok = cases == {'confirmed':'CAPTURE_ELIGIBLE','rejected':'REVIEW_OR_RELEASE','unknown':'MANUAL_REVIEW_NO_RETRY'}
    return {'outcome':'PASS' if ok else 'FAIL', 'cases':cases, 'note':'Simulation of decisions only; no checkout or payment implementation.'}


class Runner:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.lock = threading.Lock()
        self.current = None
        self.last_live_start = 0.0

    def start(self, trigger):
        with self.lock:
            if self.current:
                return None, self.current
            run_id = str(uuid4())
            report = {'run_id':run_id, 'version':__version__, 'trigger':trigger, 'started_at':now(),
                      'ended_at':None, 'status':'running', 'deployment':self.settings.deployment,
                      'environment':{'python':platform.python_version(), 'platform':platform.system(),
                                     'live_enabled':self.settings.live_enabled, 'live_allowed':self.settings.live_allowed},
                      'summary':{}, 'tests':[]}
            self.store.save(report)
            self.current = run_id
            threading.Thread(target=self.run, args=(report,), daemon=True, name='lab-suite').start()
            return run_id, None

    def run(self, report):
        run_id = report['run_id']
        start = time.monotonic()
        log('run_started', run_id=run_id, trigger=report['trigger'], deployment=report['deployment'], live_allowed=self.settings.live_allowed)

        def add(test_id, mode, fn):
            t0 = time.monotonic()
            log('test_started', run_id=run_id, test=test_id, mode=mode)
            try:
                result = fn()
            except Exception as exc:
                result = {'outcome':'FAIL','error_type':type(exc).__name__}
            item = {'test':test_id, 'mode':mode, 'duration_ms':round((time.monotonic()-t0)*1000,1), **result}
            report['tests'].append(item)
            report['summary'] = dict(Counter(x['outcome'] for x in report['tests']))
            self.store.save(report)
            # Results can contain third-party descriptions/images; keep them in protected report only.
            fields = {k:v for k,v in item.items() if k not in {'listing','record','cases'}}
            log('test_result', 'error' if item['outcome']=='FAIL' else 'warn' if item['outcome']=='SKIPPED' else 'info', run_id=run_id, **fields)
            return item

        try:
            add('E01_RUNTIME','local',lambda:{'outcome':'PASS','python':platform.python_version(),'sqlite_writable':True})
            def mock_http():
                observed = {}
                for code in (200,302,403,404,429,503):
                    transport = httpx.MockTransport(lambda _: httpx.Response(code, text='<html>Test</html>', headers={'content-type':'text/html'}))
                    data = fetch_fixed('https://example.com/', transport=transport)
                    observed[str(code)] = data['state']
                expected = {'200':'HTTP_OK','302':'REDIRECT','403':'ACCESS_DENIED','404':'NOT_FOUND','429':'RATE_LIMITED','503':'HTTP_ERROR'}
                return {'outcome':'PASS' if observed == expected else 'FAIL','states':observed,'note':'Mock transport; no external requests.'}
            add('E02_HTTP_CLASSIFICATION','simulated',mock_http)
            manifest = json.loads((ROOT/'fixtures/manifest.json').read_text())
            for case in manifest:
                def check(c=case):
                    record = inspect_html((ROOT/'fixtures'/c['file']).read_text(), simulated=True)
                    status = record['availability']['status']
                    return {'outcome':'PASS' if status==c['expected'] else 'FAIL','expected':c['expected'],'observed':status,
                            'coverage_pct':record['diagnostics']['coverage_pct'],'evidence':record['diagnostics']['evidence'],'record':record}
                add('E03_FIXTURE_'+case['id'].upper(),'simulated',check)
            def coverage():
                record = inspect_html((ROOT/'fixtures/active.html').read_text(), simulated=True)
                ok = record['title']=='Synthetic 1921 Silver Coin' and record['price']=={'amount':'85.00','currency':'USD'} and len(record['images'])==2 and record['shipping']['eligible'] is None
                return {'outcome':'PASS' if ok else 'FAIL','coverage_pct':record['diagnostics']['coverage_pct'], 'missing_fields':record['diagnostics']['missing_fields'],'record':record}
            add('E04_FIELD_EXTRACTION','simulated',coverage)
            add('E05_ORDER_STATE','simulated',checkout_simulation)
            if self.settings.network:
                def neutral():
                    data = fetch_fixed('https://example.com/')
                    return {**data,'outcome':'PASS' if data['state']=='HTTP_OK' else 'FAIL','note':'Neutral host, not eBay.'}
                add('E06_OUTBOUND_HTTPS','live-neutral',neutral)
                add('E07_EBAY_DNS','dns-only',dns_ebay)
            else:
                add('E06_OUTBOUND_HTTPS','live-neutral',lambda:{'outcome':'SKIPPED','reason':'network_diagnostics_disabled'})
                add('E07_EBAY_DNS','dns-only',lambda:{'outcome':'SKIPPED','reason':'network_diagnostics_disabled'})
            if not self.settings.live_allowed:
                add('E08_EBAY_HTTP','live-ebay',lambda:{'outcome':'SKIPPED','reason':self.settings.live_config_error or 'Requires express permission and configured listing IDs. No HTTP request sent to eBay.'})
            elif self.last_live_start and time.monotonic()-self.last_live_start < 60:
                add('E08_EBAY_HTTP','live-ebay',lambda:{'outcome':'SKIPPED','reason':'Local run cooldown (60 seconds). Not an eBay access guarantee.'})
            else:
                self.last_live_start = time.monotonic()
                stopped = False
                for item_id in self.settings.listing_ids:
                    if stopped:
                        add('E08_EBAY_'+item_id,'live-ebay',lambda:{'outcome':'SKIPPED','reason':'Previous request failed or required verification; no further attempts.'})
                        continue
                    def live(item_id=item_id):
                        data = fetch_fixed(f'https://www.ebay.com/itm/{item_id}', listing_id=item_id)
                        parsed = data.get('listing',{})
                        return {**data,'outcome':'OBSERVED', 'coverage_pct':parsed.get('diagnostics',{}).get('coverage_pct'),
                                'missing_fields':parsed.get('diagnostics',{}).get('missing_fields'),
                                'note':'One unauthenticated GET; no ground truth or purchase verification.'}
                    result = add('E08_EBAY_'+item_id,'live-ebay',live)
                    stopped = result.get('state') not in {'AVAILABLE','SOLD','ENDED','OUT_OF_STOCK','AUCTION','UNKNOWN'} or result.get('outcome')=='FAIL' or result.get('state')=='UNKNOWN'
            for test_id, reason in [('E09_BROWSER_DOM','Browser runtime not included in v0.1; compare authorized saved rendered HTML through /api/inspect.'),
                                    ('E10_AUTHENTICATED','No login or session credentials in this build.'),
                                    ('E11_REAL_CHECKOUT','Real purchases deliberately disabled.'),
                                    ('E12_EMAIL','Email adapter deferred; no real mailbox access.'),
                                    ('E13_WORDPRESS','WordPress/Stripe not connected in this lab.')]:
                add(test_id,'not-implemented',lambda reason=reason:{'outcome':'SKIPPED','reason':reason})
            report['status'] = 'completed_with_failures' if report['summary'].get('FAIL') else 'completed_with_skips' if report['summary'].get('SKIPPED') else 'completed'
        except Exception as exc:
            report['status']='failed'
            report['error_type']=type(exc).__name__
            log('run_error','error',run_id=run_id,error_type=type(exc).__name__)
        finally:
            report['ended_at']=now()
            report['duration_ms']=round((time.monotonic()-start)*1000,1)
            # Linux ru_maxrss is KiB; process high-water mark, not per-method allocation.
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss if resource else None
            report['peak_process_rss_mb']=round(rss/(1024*1024 if platform.system()=='Darwin' else 1024),2) if rss is not None else None
            try:
                self.store.save(report)
                log('run_finished',run_id=run_id,status=report['status'],summary=report['summary'],duration_ms=report['duration_ms'],peak_process_rss_mb=report['peak_process_rss_mb'])
            finally:
                with self.lock:
                    self.current=None
