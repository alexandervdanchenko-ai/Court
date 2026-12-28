import unittest
from admincenter import infra_health as H
from admincenter.local_health_collector import Reading,BackupEvidence,ReleaseEvidence,LocalIndicators,LocalHealthAdapter,disk_percent
NOW=1_000_000
POLICY=H.BackupPolicy(86400,7*86400)
class Fake:
    def __init__(self,data):self.data=data;self.calls=0
    def read_cached(self):self.calls+=1;return self.data
class Broken:
    def read_cached(self):raise RuntimeError('private fixture detail')
def at(value,age=10):return Reading(NOW-age,value)
def healthy():return LocalIndicators(web=at('ok'),account=at('ok'),database=at('ok'),mail=at('ok'),updates=at('ok'),memory_pct=at(35),disk_pct=at(45),backup=at(BackupEvidence('ok',NOW-1000,NOW-2000)),release=at(ReleaseEvidence('b65217','verified')))
class LocalHealthTests(unittest.TestCase):
    def test_exact_fresh_and_single_cached_read(self):
        source=Fake(healthy());adapter=LocalHealthAdapter(source,lambda:NOW);state=H.collect(adapter,NOW,POLICY)
        self.assertEqual((state.overall,state.backup_freshness,state.stable_version,source.calls),('ok','fresh','b65217',1))
    def test_liveness_not_dependency_health(self):
        state=H.collect(LocalHealthAdapter(Fake(LocalIndicators(web=at('ok'))),lambda:NOW),NOW,POLICY)
        self.assertEqual(dict(state.services),dict(web='ok',account='unknown',database='unknown',mail='unknown',updates='unknown'))
        self.assertEqual(state.overall,'unknown');self.assertIsNone(state.backup_at)
    def test_stale_and_future_indicators_not_relabelled_fresh(self):
        source=Fake(LocalIndicators(web=at('ok',301),database=at('ok',-1),memory_pct=at(9,301),release=at(ReleaseEvidence('b65217','verified'),301)))
        state=H.collect(LocalHealthAdapter(source,lambda:NOW),NOW,POLICY)
        self.assertEqual(state.overall,'unknown');self.assertEqual(dict(state.services)['web'],'unknown');self.assertEqual(dict(state.services)['database'],'unknown');self.assertIsNone(state.memory_pct);self.assertIsNone(state.stable_version)
    def test_malformed_and_failure_redaction(self):
        source=Fake(LocalIndicators(web=at('private fixture detail'),memory_pct=at(True),backup=at(BackupEvidence('ok',None,None)),release=at(ReleaseEvidence('<script>','verified'))))
        html=H.render_adapter(LocalHealthAdapter(source,lambda:NOW),NOW,POLICY)
        self.assertNotIn('private fixture detail',html);self.assertNotIn('<script>',html)
        html=H.render_adapter(LocalHealthAdapter(Broken(),lambda:NOW),NOW,POLICY);self.assertNotIn('private fixture detail',html);self.assertIn('Нет подтверждения',html)
    def test_old_backup_is_not_healthy(self):
        from dataclasses import replace
        data=replace(healthy(),backup=at(BackupEvidence('ok',NOW-86401,NOW-2000)))
        state=H.collect(LocalHealthAdapter(Fake(data),lambda:NOW),NOW,POLICY)
        self.assertEqual((state.overall,state.backup_freshness),('degraded','stale'))
    def test_invalid_backup_future_and_release_unknown(self):
        data=LocalIndicators(backup=at(BackupEvidence('ok',NOW-1,None)),release=at(ReleaseEvidence(None,'verified')))
        state=H.collect(LocalHealthAdapter(Fake(data),lambda:NOW),NOW,POLICY);self.assertEqual((state.backup_state,state.release_state),('unknown','unknown'))
    def test_disk_primitive_and_clock(self):
        self.assertEqual(disk_percent(1000,501),50)
        for total,used in [(0,0),(100,101),(True,0),(100,-1)]:self.assertIsNone(disk_percent(total,used))
        self.assertIsNone(H.collect(LocalHealthAdapter(Fake(healthy()),lambda:True),NOW,POLICY))
if __name__=='__main__':unittest.main()
