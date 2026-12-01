import copy
import datetime as dt
import unittest
import json
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo
from event_queue import merge, russian_link
from map_quality import canonical_tags, deadline_state, interface_hash, replace_field, validate
from export_open_map import read_public_fields
from run_status import assess


class PipelineTests(unittest.TestCase):
    def test_queue_survives_repeated_deltas_and_outage(self):
        row = {'s':'OFAC','i':'1','t':'e','n':'Acme','a':[],'p':'CYBER','c':'Russia','x':[], 'd':'2026-12-01','op':'add'}
        index={'cols':list(row), 'e':[list(row.values())]}
        delta={'built':'2026-12-01T10:00Z','items':[row, {**row,'i':'2','op':'del'}]}
        queue=merge(delta,{},index)
        self.assertEqual(len(queue['items']),1)
        self.assertTrue(queue['items'][0]['russian_link'])
        self.assertEqual(merge(delta,queue,index),queue)
        self.assertEqual(merge({'built':delta['built'],'items':[]},queue,index),queue)
        # A non-Russia sanctions programme must still select a Russian entity.
        self.assertTrue(russian_link(row))
        # Unknown-country additions are retained for review as well.
        second=merge({**delta,'items':[{**row,'i':'3','c':''}]},queue,{'cols':[],'e':[]})
        self.assertEqual(len(second['items']),2)

    def test_relisting_is_a_new_event(self):
        a={'s':'UK','i':'1','n':'Entity','op':'add','d':'2026-11-01'}
        b={**a,'d':'2026-12-01'}
        q=merge({'built':'2026-12-01T10:00Z','items':[a,b]}, {}, {'cols':[],'e':[]})
        self.assertEqual(len(q['items']),2)

    def test_timezone_and_delivery_deadline(self):
        data={'map':{'cut':'01.12.2026'},'lists':{'checked_at':'2026-12-01T06:00:00Z'},'delivery':{'items':[]}}
        now=dt.datetime(2026,12,1,7,0,tzinfo=dt.timezone.utc)
        self.assertEqual(assess(data,now),[])
        data['map']['cut']='30.11.2026'
        self.assertEqual(len(assess(data,now)),1) # 08:00 Amsterdam, not Irkutsk.
        data['map']['cut']='01.12.2026'
        data['delivery']['items']=[{'observed_at':'2026-12-01T04:00Z','status':'needs_primary_review'}]
        self.assertEqual(len(assess(data,now)),1)
        data['delivery']['items'][0]['status']='excluded'
        self.assertEqual(assess(data,now),[])
        # IANA timezone tracks winter and summer without a fixed UTC offset.
        self.assertEqual(dt.datetime(2026,7,1,tzinfo=ZoneInfo('Europe/Amsterdam')).utcoffset(),dt.timedelta(hours=2))

    def test_elapsed_is_not_completed(self):
        item={'date':'2026-11-30'}
        self.assertEqual(deadline_state(item,dt.date(2026,12,1)),'overdue')
        self.assertEqual(deadline_state({**item,'resolved':True},dt.date(2026,12,1)),'resolved')

    def test_tags_and_interface_boundary(self):
        self.assertEqual(canonical_tags(['SDN','листинг','SDN']),['Скрининг'])
        self.assertEqual(canonical_tags(['unknown new tag']),['Иные меры'])
        h='\nlet MAP_META = {"cut":"01.12.2026"};\n<style>div{color:red}</style>'
        self.assertEqual(interface_hash(h),interface_hash(h.replace('01.12.2026','02.12.2026')))
        self.assertNotEqual(interface_hash(h),interface_hash(h.replace('red','blue')))

    def test_publication_rejects_bad_data_and_stale_static_html(self):
        root=Path(__file__).resolve().parents[2]
        html=(root/'index.html').read_text(encoding='utf-8-sig')
        data=read_public_fields(html)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'index.html'
            missing=copy.deepcopy(data['sections'])
            missing[0]['items'][0]['source'].pop('level')
            path.write_text(replace_field(html,'SECTIONS',missing),encoding='utf-8')
            with self.assertRaises(AssertionError):validate(path,False)
            path.write_text(html.replace('id="shareCutoff">'+data['meta']['cut'],'id="shareCutoff">01.01.2000'),encoding='utf-8')
            with self.assertRaises(AssertionError):validate(path,False)
            registry=copy.deepcopy(data['sourceRegistry'])
            old=next(x for g in registry['groups'] for x in g['items'] if x.get('carriedFrom'))
            old.pop('carriedFrom')
            path.write_text(replace_field(html,'SOURCE_REGISTRY',registry),encoding='utf-8')
            with self.assertRaises(AssertionError):validate(path,False)


if __name__ == '__main__': unittest.main()
