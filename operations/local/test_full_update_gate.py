import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import full_update_gate as gate

class CompletionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'.codex').mkdir();(self.root/'repo-remote').mkdir();(self.root/'outputs').mkdir()
        self.now=dt.datetime(2026,12,10,4,0,tzinfo=gate.ZONE)
        self.html=b'const EVENTS_ENCRYPTED = {"ciphertext":"fixture"};<!-- WS-SCRIPTS-START -->workplace-v1<!-- WS-SCRIPTS-END -->'
        self.digest=gate.sha(self.html);(self.root/'repo-remote/index.html').write_bytes(self.html)
        self.audit={'cut':'10.12.2026','full_substantive_cycle_complete':True,'reviewed_sections':gate.SECTIONS,'coverage':'partial_explicit_limits'}
        self.put('outputs/audit.json',self.audit)
        self.private={'completed_at':'2026-12-10T02:00:00+01:00','all_measures_checked':True,'watchlist_checked':True,'beneficiaries_checked':True}
        self.put('.codex/restricted-daily-review.json',self.private)
        self.attest={'html_sha256':self.digest,'cut':'10.12.2026','secure_map':True,'private_smoke':True,'visual':True}
        self.put('repo-remote/validation-attestation.json',self.attest)
        self.proof={'html_sha256':self.digest,'workflows':[{'name':n,'conclusion':'success'} for n in ['Индекс, календарь и проверка источников','Публикация GitHub Pages']],'public_files':[{'file':n,'status':200,'sha256':self.digest} for n in ['index.html','map-data-open.json','screen-index.json','deadlines.ics','status.json']]}
        self.put('outputs/proof.json',self.proof)
        self.journal={'schema':'cm21-daily-release/2','status':'complete','html_sha256':self.digest,'audit_path':'outputs/audit.json','audit_sha256':gate.sha((self.root/'outputs/audit.json').read_bytes()),'proof_path':'outputs/proof.json'}
        self.put('.codex/daily-release-review.json',self.journal)
    def put(self,name,value):(self.root/name).write_text(json.dumps(value),encoding='utf-8')
    def check(self):return gate.inspect(self.root,self.now)
    def test_completed_release_with_honest_source_limits_does_not_repeat_audit(self):
        self.assertEqual(self.check()['phase'],'complete');self.assertFalse(self.check()['due'])
    def test_a_date_or_successful_smoke_is_not_substantive_audit(self):
        self.audit['full_substantive_cycle_complete']=False;self.put('outputs/audit.json',self.audit);self.assertEqual(self.check()['phase'],'audit')
    def test_all_seven_sections_are_required(self):
        self.audit['reviewed_sections']=gate.SECTIONS[:-1];self.put('outputs/audit.json',self.audit);self.assertEqual(self.check()['phase'],'audit')
    def test_events_and_workplace_are_not_daily_audit_requirements(self):
        self.assertNotIn('events',gate.SECTIONS);self.assertEqual(self.check()['phase'],'complete')
    def test_old_restricted_audit_cannot_complete_today(self):
        self.private['completed_at']='2026-12-09T23:59:59+01:00';self.put('.codex/restricted-daily-review.json',self.private);self.assertEqual(self.check()['phase'],'audit')
    def test_changed_html_requires_new_validation(self):
        (self.root/'repo-remote/index.html').write_bytes(self.html+b' ');self.assertEqual(self.check()['phase'],'validation')
    def test_failed_pages_resumes_publication_without_repeating_audit(self):
        self.proof['workflows'][1]['conclusion']='failure';self.put('outputs/proof.json',self.proof);self.assertEqual(self.check()['phase'],'publication')
    def test_pending_completion_record_resumes_record_only(self):
        self.journal['status']='audit_complete_pending_publication';self.put('.codex/daily-release-review.json',self.journal);self.assertEqual(self.check()['phase'],'record')
    def test_public_failure_is_not_false_success_or_reason_to_repeat_legal_work(self):
        with mock.patch.object(gate,'remote_proof',side_effect=TimeoutError):
            result=gate.inspect(self.root,self.now,remote=True);self.assertEqual(result['phase'],'publication');self.assertTrue(result['due'])
    def test_before_one_and_weekend_do_not_start_a_release(self):
        for now in [dt.datetime(2026,12,10,0,59,tzinfo=gate.ZONE),dt.datetime(2026,12,12,4,tzinfo=gate.ZONE)]:self.assertFalse(gate.inspect(self.root,now)['due'])
    def test_event_payload_change_is_detected_without_decrypting(self):
        self.assertNotEqual(gate.excluded_fingerprints(self.html.decode()),gate.excluded_fingerprints(self.html.decode().replace('fixture','changed')))
    def test_workplace_implementation_change_is_detected_without_private_data(self):
        self.assertNotEqual(gate.excluded_fingerprints(self.html.decode()),gate.excluded_fingerprints(self.html.decode().replace('workplace-v1','workplace-v2')))
    def test_record_refuses_write_without_exact_project_lease(self):
        with mock.patch.dict('os.environ',{},clear=True):
            with self.assertRaises(ValueError):gate.assert_writer(self.root)

if __name__=='__main__':unittest.main()
