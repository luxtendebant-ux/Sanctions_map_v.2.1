import datetime as dt
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
import urllib.error
import critical_scan as scan
import critical_update as gate
import full_update_gate as full

class ScanTests(unittest.TestCase):
 def setUp(self):self.now=dt.datetime(2026,12,14,4,tzinfo=scan.ZONE).astimezone(dt.timezone.utc)
 def row(self,title='Russia imposes new export ban on lithium',date='Mon, 14 Dec 2026 01:00:00 GMT'):
  return {'name':'fixture','ok':True,'level':'A','items':[{'url':'https://example.test/new?utm_source=x','title':title,'snippet':'','published':date}]}
 def test_recent_critical_signal_queues_without_a_model(self):
  state,queue,n=scan.merge_candidates({}, {'items':{}},[self.row()],self.now)
  self.assertEqual(n,1);self.assertEqual(next(iter(queue['items'].values()))['status'],'pending')
 def test_routine_and_speculation_do_not_queue(self):
  for title in ['Russian weather forecast','Russia may consider a new sanctions proposal','Товарооборот России вырос до 61 млрд','ЦБ предложили увеличить капитал банков РФ с базовой лицензией','Главы МИД ЕС утвердят пакет санкций против РФ','Каллас ожидает одобрения санкций против РФ','Болгария согласилась ввести санкции против России','Военная операция на Украине. Онлайн']:
   self.assertEqual(scan.merge_candidates({}, {'items':{}},[self.row(title)],self.now)[2],0)
 def test_cold_start_old_or_undated_news_is_baseline(self):
  for date in ['Fri, 04 Dec 2026 01:00:00 GMT',None]:self.assertEqual(scan.merge_candidates({}, {'items':{}},[self.row(date=date)],self.now)[2],0)
 def test_known_current_card_does_not_create_cold_start_task(self):
  self.assertEqual(scan.merge_candidates({}, {'items':{}},[self.row()],self.now,{'https://example.test/new'})[2],0)
 def test_dedup_and_date_only_changes(self):
  state,q,_=scan.merge_candidates({}, {'items':{}},[self.row()],self.now)
  self.assertEqual(scan.merge_candidates(state,q,[self.row(date='Mon, 14 Dec 2026 02:00:00 GMT')],self.now)[2],0)
 def test_failed_source_preserves_pending_and_seen(self):
  state,q,_=scan.merge_candidates({}, {'items':{}},[self.row()],self.now)
  new,newq,n=scan.merge_candidates(state,q,[{'ok':False,'items':[]}],self.now)
  self.assertEqual(q,newq);self.assertEqual(state['seen'],new['seen']);self.assertEqual(n,0)
 def test_restored_or_new_source_has_its_own_cold_baseline(self):
  state,q,n=scan.merge_candidates({'initialized':True,'seen':{},'observed_sources':['other']},{'items':{}},[self.row(date=None)],self.now)
  self.assertEqual(n,0)
  self.assertEqual(scan.merge_candidates(state,q,[self.row(title='Russia imposes new export ban on helium',date=None)],self.now)[2],1)
 def test_tracking_links_are_one_event(self):
  self.assertEqual(scan.canonical('https://x.test/a?utm_source=a&law=7#top'),'https://x.test/a?law=7')
 def test_slot_04_19_weekends_and_dst(self):
  self.assertEqual(scan.latest_slot(dt.datetime(2026,12,12,19,1,tzinfo=scan.ZONE)),'2026-12-12T19:00:00+01:00')
  self.assertEqual(scan.latest_slot(dt.datetime(2027,3,28,4,1,tzinfo=scan.ZONE)),'2027-03-28T04:00:00+02:00')
  self.assertEqual(scan.latest_slot(dt.datetime(2027,10,31,4,1,tzinfo=scan.ZONE)),'2027-10-31T04:00:00+01:00')
 def test_rss_is_parsed_as_data(self):
  raw=b'<rss><channel><item><title>Russia export ban</title><link>https://x.test/1</link><pubDate>Mon, 14 Dec 2026 01:00:00 GMT</pubDate></item></channel></rss>'
  self.assertEqual(scan.entries(raw,'https://x.test/')[0]['title'],'Russia export ban')
 def test_failed_conditional_fetch_never_erases_good_cache(self):
  with tempfile.TemporaryDirectory() as tmp:
   cache=Path(tmp);source={'name':'x','url':'https://x.test/feed','level':'A','kind':'index'};p=cache/(scan.sha(source['url'])+'.json');p.write_text(json.dumps({'etag':'old','items':[{'title':'old'}]}))
   def fail(*a,**k):raise TimeoutError()
   self.assertFalse(scan.fetch(source,cache,fail)['ok']);self.assertEqual(json.loads(p.read_text())['etag'],'old')

class GateTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
  for folder in ['.codex','repo-remote','outputs/evidence']:(self.root/folder).mkdir(parents=True,exist_ok=True)
  self.day=dt.datetime.now(gate.ZONE).date();self.cut=self.day.strftime('%d.%m.%Y');self.now=dt.datetime.combine(self.day,dt.time(19),gate.ZONE)
  self.html='const MAP_META = '+json.dumps({'cut':self.cut})+';\nconst FATCA_CARDS = [];\nconst RESTRICTED_ENCRYPTED = {"ciphertext":"secret-fixture"};\nconst EVENTS_ENCRYPTED = {"ciphertext":"events-fixture"};\n<!-- WS-SCRIPTS-START -->workplace<!-- WS-SCRIPTS-END -->\nconst EXEC_SUMMARY = {"text":"old"};'
  (self.root/'repo-remote/index.html').write_text(self.html,encoding='utf-8');self.baseline={'cut':self.cut,'html_sha256':full.sha(self.html.encode()),'protected_fingerprints':gate.protected(self.html),'excluded_fingerprints':full.excluded_fingerprints(self.html)}
  self.put('.codex/critical-update-queue.json',{'items':{'event':{'event_id':'event','status':'pending'}}})
  self.activity={'known':True,'active':False}
 def put(self,name,value):(self.root/name).write_text(json.dumps(value),encoding='utf-8')
 def test_no_signal_does_not_inspect_or_call_full_agent(self):
  self.put('.codex/critical-update-queue.json',{'items':{}})
  with mock.patch.object(gate,'full_activity',side_effect=AssertionError('unneeded activity call')):self.assertFalse(gate.status(self.root,self.now)['ready'])
 def test_active_full_agent_defers_critical_worker(self):
  self.assertEqual(gate.status(self.root,self.now,{'known':True,'active':True})['reason'],'full_agent_active_or_unknown')
 def test_unknown_full_agent_is_fail_closed(self):
  self.assertTrue(gate.full_activity(self.root,self.root/'absent-home')['active'])
 def test_busy_writer_is_not_removed(self):
  path=self.root/'.codex/project-run.lock';path.write_text('{"owner":"other"}')
  self.assertEqual(gate.status(self.root,self.now,self.activity)['reason'],'writer_busy');self.assertTrue(path.exists())
 def test_new_worker_does_not_overlap_live_critical_worker(self):
  with mock.patch.object(gate,'worker_alive',return_value=True):self.assertEqual(gate.status(self.root,self.now,self.activity)['reason'],'critical_worker_active')
 def test_full_recovery_has_priority_04_but_not_19(self):
  with mock.patch.object(full,'inspect',return_value={'phase':'audit'}):
   workday=dt.datetime(2026,12,14,4,tzinfo=gate.ZONE)
   self.assertEqual(gate.status(self.root,workday,self.activity)['reason'],'full_recovery_priority')
   self.assertTrue(gate.status(self.root,workday.replace(hour=19),self.activity)['ready'])
 def test_unsuccessful_review_waits_for_next_slot_not_fifteen_minutes(self):
  now=dt.datetime(2026,12,14,9,18,tzinfo=gate.ZONE)
  self.assertEqual(gate.retry_time(now)['next_attempt'],'2026-12-14T19:00:00+01:00')
  self.assertEqual(gate.retry_time(now.replace(hour=19))['next_attempt'],'2026-12-15T04:00:00+01:00')
  self.assertEqual(gate.retry_time(dt.datetime(2027,3,27,19,1,tzinfo=gate.ZONE))['next_attempt'],'2027-03-28T04:00:00+02:00')
  self.put('.codex/critical-worker-state.json',{'phase':'pending_retry',**gate.retry_time(now)})
  self.assertEqual(gate.status(self.root,now+dt.timedelta(minutes=15),self.activity)['reason'],'retry_cooldown')
 def test_targeted_summary_edit_is_allowed(self):gate.validate_scope(self.baseline,self.html.replace('"old"','"new"'))
 def test_quick_update_cannot_advance_full_cut(self):
  with self.assertRaises(ValueError):gate.validate_scope(self.baseline,self.html.replace(self.cut,'01.01.2099'))
 def test_private_events_workplace_fatca_cannot_change(self):
  for old,new in [('secret-fixture','changed'),('events-fixture','changed'),('workplace','changed'),('FATCA_CARDS = []','FATCA_CARDS = [1]')]:
   with self.assertRaises(ValueError):gate.validate_scope(self.baseline,self.html.replace(old,new))
 def test_media_is_not_accepted_as_primary_law(self):
  evidence={'source_is_primary':True,'url':'https://www.reuters.com/test','issuing_authority':'fixture','location':'p1','basis':'A substantial explicit legal review','document_sha256':'0'*64,'document_path':'outputs/evidence/doc.txt'}
  with self.assertRaises(ValueError):gate.validate_evidence(self.root,[evidence])
 def test_evidence_binds_to_real_public_bytes(self):
  raw=b'Primary official legal text';(self.root/'outputs/evidence/doc.txt').write_bytes(raw)
  e={'source_is_primary':True,'url':'https://ofac.treasury.gov/test','issuing_authority':'OFAC','location':'p1','basis':'Substantive terms and date checked','document_sha256':full.sha(raw),'document_path':'outputs/evidence/doc.txt'}
  gate.validate_evidence(self.root,[e]);e['document_sha256']='0'*64
  with self.assertRaises(ValueError):gate.validate_evidence(self.root,[e])
 def test_document_path_cannot_escape_project(self):
  with self.assertRaises(ValueError):gate.safe_path(self.root,'../private-key.txt')
 def test_sqlite_activity_only_current_automation(self):
  home=self.root/'home';(home/'sqlite').mkdir(parents=True);self.put('.codex/full-update-automation.json',{'automation_id':'current'})
  with contextlib.closing(sqlite3.connect(home/'sqlite/codex.db')) as c, c:
   c.execute('create table automation_runs(automation_id text,thread_id text,status text)');c.execute("insert into automation_runs values('old','stale','IN_PROGRESS')")
  self.assertFalse(gate.full_activity(self.root,home)['active'])
  with contextlib.closing(sqlite3.connect(home/'sqlite/codex.db')) as c, c:c.execute("insert into automation_runs values('current','live','IN_PROGRESS')")
  self.assertTrue(gate.full_activity(self.root,home)['active'])

 def publication_fixture(self,older_full=False):
  full_cut=(self.day-dt.timedelta(days=3)).strftime('%d.%m.%Y') if older_full else self.cut
  if older_full:self.html=self.html.replace(self.cut,full_cut);self.cut=full_cut
  original=self.html
  full_audit={'cut':self.cut,'full_substantive_cycle_complete':True,'reviewed_sections':full.SECTIONS,'completed_at':'original-real-audit-time'}
  self.put('outputs/full-audit.json',full_audit)
  self.put('.codex/restricted-daily-review.json',{'completed_at':(self.day-dt.timedelta(days=3) if older_full else self.day).isoformat()+'T01:00:00+01:00','all_measures_checked':True,'watchlist_checked':True,'beneficiaries_checked':True})
  journal={'schema':'cm21-daily-release/2','status':'complete','html_sha256':full.sha(original.encode()),'audit_path':'outputs/full-audit.json','audit_sha256':full.sha((self.root/'outputs/full-audit.json').read_bytes()),'proof_path':'outputs/old-proof.json'}
  self.put('.codex/daily-release-review.json',journal)
  baseline={'schema':'cm21-critical-baseline/1','cut':self.cut,'html_sha256':full.sha(original.encode()),'protected_fingerprints':gate.protected(original),'excluded_fingerprints':full.excluded_fingerprints(original),'full_journal_sha256':full.sha((self.root/'.codex/daily-release-review.json').read_bytes())}
  self.put('outputs/baseline.json',baseline)
  current=original.replace('"old"','"new"');(self.root/'repo-remote/index.html').write_bytes(current.encode());digest=full.sha(current.encode())
  self.put('repo-remote/validation-attestation.json',{'html_sha256':digest,'cut':self.cut,'secure_map':True,'private_smoke':True,'visual':True})
  proof={'html_sha256':digest,'workflows':[{'name':n,'conclusion':'success'} for n in ['Индекс, календарь и проверка источников','Публикация GitHub Pages']],'public_files':[{'file':n,'status':200,'sha256':digest} for n in ['index.html','map-data-open.json','screen-index.json','deadlines.ics','status.json']]}
  self.put('outputs/proof.json',proof)
  raw=b'Official primary material and operative provision';(self.root/'outputs/evidence/doc.txt').write_bytes(raw)
  audit={'critical_substantive_review_complete':True,'reviewed_scope':['executive-summary'],'event_ids':['event'],'primary_evidence':[{'source_is_primary':True,'url':'https://ofac.treasury.gov/fixture','issuing_authority':'OFAC','location':'operative paragraph 1','basis':'Read the operative legal text and applicable effective date','document_sha256':full.sha(raw),'document_path':'outputs/evidence/doc.txt'}]}
  self.put('outputs/critical-audit.json',audit)

 def test_critical_success_preserves_today_full_completion_and_next_workday_audit(self):
  self.publication_fixture();private=(self.root/'.codex/restricted-daily-review.json').read_bytes()
  with mock.patch.object(full,'assert_writer'),mock.patch.object(gate,'full_activity',return_value=self.activity),mock.patch.object(full,'remote_proof',return_value=[]):
   result=gate.record(self.root,self.root/'outputs/baseline.json',self.root/'outputs/critical-audit.json',self.root/'outputs/proof.json')
  self.assertTrue(result['same_day_full_record_refreshed']);self.assertFalse(result['full_cut_advanced'])
  self.assertEqual(full.inspect(self.root,self.now)['phase'],'outside_schedule' if self.day.weekday()>4 else 'complete')
  next_day=self.now+dt.timedelta(days=1)
  while next_day.weekday()>4:next_day+=dt.timedelta(days=1)
  self.assertEqual(full.inspect(self.root,next_day)['phase'],'audit')
  self.assertEqual(private,(self.root/'.codex/restricted-daily-review.json').read_bytes())
  self.assertEqual(json.loads((self.root/'outputs/full-audit.json').read_text(encoding='utf-8'))['completed_at'],'original-real-audit-time')

 def test_critical_success_does_not_certify_an_old_full_audit_as_today(self):
  self.publication_fixture(older_full=True);before=(self.root/'.codex/daily-release-review.json').read_bytes()
  with mock.patch.object(full,'assert_writer'),mock.patch.object(gate,'full_activity',return_value=self.activity),mock.patch.object(full,'remote_proof',return_value=[]):
   result=gate.record(self.root,self.root/'outputs/baseline.json',self.root/'outputs/critical-audit.json',self.root/'outputs/proof.json')
  self.assertFalse(result['same_day_full_record_refreshed'])
  self.assertEqual(before,(self.root/'.codex/daily-release-review.json').read_bytes())

 def test_changed_full_release_is_not_overwritten(self):
  self.publication_fixture();self.put('.codex/daily-release-review.json',{'status':'new-full-release'})
  with mock.patch.object(full,'assert_writer'),mock.patch.object(gate,'full_activity',return_value=self.activity):
   with self.assertRaises(ValueError):gate.record(self.root,self.root/'outputs/baseline.json',self.root/'outputs/critical-audit.json',self.root/'outputs/proof.json')

 def test_record_refuses_a_full_agent_that_started_during_review(self):
  self.publication_fixture()
  with mock.patch.object(full,'assert_writer'),mock.patch.object(gate,'full_activity',return_value={'active':True}):
   with self.assertRaisesRegex(ValueError,'Full agent active'):gate.record(self.root,self.root/'outputs/baseline.json',self.root/'outputs/critical-audit.json',self.root/'outputs/proof.json')

if __name__=='__main__':unittest.main()
