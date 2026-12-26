"""Offline catalogue and staged independent-admission contract."""
import json
import tomllib
import unittest
from unittest import mock
from courtmon import mcp_client_catalog as C
from courtmon import mcp_policy as P

LAUNCHER = r"C:\Users\Fixture Name\AppData\Local\CourtMonitor-commercial\CourtMonitor.exe"
def preview(client, scope="documents", **kw):
    return C.preview_local(client, LAUNCHER, scope, **dict(
        {"consent_to_preview": True, "acknowledge_shared_grant": True}, **kw))

PAGED_META = {"list_cases_page", "case_records_page"}
PAGED_DOCS = {"case_documents_page", "read_case_document_page", "read_case_document_bytes_page"}

def expected_filter(scope):
    if PAGED_META <= P.METADATA and PAGED_DOCS <= P.DOCUMENTS - P.METADATA:
        return PAGED_META | (PAGED_DOCS if scope == "documents" else set())
    return ((P.METADATA | P.DOCUMENTS) if scope == "documents" else P.METADATA) - PAGED_META - PAGED_DOCS

class CatalogueTests(unittest.TestCase):
    def test_catalogue_distinguishes_chatgpt_plan_only(self):
        self.assertEqual(len(C.BY_KEY),7)
        self.assertEqual(C.BY_KEY["chatgpt"].transport,"plan-only")
        self.assertIn("Secure MCP Tunnel",C.BY_KEY["chatgpt"].location_hint)
        with self.assertRaises(ValueError):preview("chatgpt")
        with self.assertRaises(ValueError):preview("kimi-web")

    def test_app_facing_catalogue_and_launcher_gate(self):
        rows=C.catalogue()
        self.assertEqual(len(rows),7)
        self.assertFalse(any(row["independent_grant_available"] for row in rows))
        copy=C.onboarding_copy()
        self.assertIn("не настроен",copy["chatgpt"])
        self.assertIn("не подключены",copy["shared_notice"])
        for bad in (False,None,1):
            with self.assertRaises(ValueError):
                C.prepare_application_preview("kimi-code",LAUNCHER,"documents",launcher_verified=bad,
                    consent_to_preview=True,acknowledge_shared_grant=True)
        self.assertEqual(C.prepare_application_preview("kimi-code",LAUNCHER,"documents",launcher_verified=True,
            consent_to_preview=True,acknowledge_shared_grant=True),preview("kimi-code"))

    def test_consent_explicit_and_shared_policy_acknowledged(self):
        for action in ({"consent_to_preview":False},{"acknowledge_shared_grant":False},
                       {"consent_to_preview":1},{"acknowledge_shared_grant":"yes"}):
            with self.assertRaises(PermissionError):preview("kimi-code",**action)
        with self.assertRaises(ValueError):preview("kimi-code","off")

    def test_all_local_configs_fixed_no_credentials_or_shell(self):
        for client in (c.key for c in C.CLIENTS if c.transport=="local-stdio"):
            p=preview(client)
            self.assertFalse(p.independent_server_grant)
            if p.format=="json": entry=json.loads(p.text)["mcpServers"][C.SERVER_NAME]
            else: entry=tomllib.loads(p.text)["mcp_servers"][C.SERVER_NAME]
            self.assertEqual(entry["command"],LAUNCHER)
            self.assertEqual(entry["args"],["--mcp"])
            self.assertFalse({"env","url","headers","token","cwd","shell","bearerTokenEnvVar"} & set(entry))
            self.assertIn("общ",p.notice)

    def test_gemini_no_trust_and_scoped_tool_filter(self):
        entry=json.loads(preview("gemini-cli","metadata").text)["mcpServers"][C.SERVER_NAME]
        self.assertIs(entry["trust"],False)
        self.assertEqual(set(entry["includeTools"]),expected_filter("metadata"))
        self.assertNotIn("read_file",entry["includeTools"])

    def test_kimi_cli_document_mode_only_existing_readers(self):
        e=json.loads(preview("kimi-code").text)["mcpServers"][C.SERVER_NAME]
        self.assertEqual(set(e["enabledTools"]),expected_filter("documents"))
        self.assertFalse(set(e["enabledTools"]) & P.CONSULTANT)
        self.assertNotIn("save_document",e["enabledTools"])

    def test_codex_prompt_mode_not_auto(self):
        e=tomllib.loads(preview("codex-cli").text)["mcp_servers"][C.SERVER_NAME]
        self.assertEqual(e["default_tools_approval_mode"],"prompt")
        self.assertEqual(set(e["enabled_tools"]),expected_filter("documents"))

    def test_complete_pagination_prefers_only_bounded_scoped_tools(self):
        scope = {"off": frozenset(), "metadata": frozenset({"list_cases"} | PAGED_META),
                 "documents": frozenset({"list_cases", "read_file"} | PAGED_META | PAGED_DOCS)}
        with mock.patch.object(C,"SCOPES",scope):
            self.assertTrue(C.paged_read_available())
            self.assertTrue(all(x["paged_read_available"] for x in C.catalogue() if x["preview_available"]))
            self.assertFalse(C.catalogue()[-1]["paged_read_available"])
            for client in ("kimi-code","gemini-cli","codex-cli"):
                for mode in ("metadata","documents"):
                    p=preview(client,mode)
                    data=tomllib.loads(p.text)["mcp_servers"][C.SERVER_NAME] if p.format=="toml" else json.loads(p.text)["mcpServers"][C.SERVER_NAME]
                    key={"kimi-code":"enabledTools","gemini-cli":"includeTools","codex-cli":"enabled_tools"}[client]
                    self.assertEqual(set(data[key]),PAGED_META | (PAGED_DOCS if mode=="documents" else set()))
                    self.assertNotIn("read_file",data[key])
            copy=C.onboarding_copy()
            self.assertIn("постраничное",copy["documents_summary"])
            self.assertIn("64 КиБ",copy["limits"])
            self.assertIn("не проверена",copy["limits"])
            self.assertIn("не настроен",copy["chatgpt"])

    def test_incomplete_or_wrong_scope_never_advertises_new_tools(self):
        for meta,docs in (({"list_cases","list_cases_page"},{"list_cases","read_file"} | PAGED_META | PAGED_DOCS),
                          ({"list_cases"} | PAGED_META | PAGED_DOCS,{"list_cases","read_file"} | PAGED_META | PAGED_DOCS),
                          ({"list_cases"} | PAGED_META,{"list_cases","read_file"} | PAGED_META | (PAGED_DOCS-{"read_case_document_bytes_page"}))):
            with mock.patch.object(C,"SCOPES",{"off":frozenset(),"metadata":frozenset(meta),"documents":frozenset(docs)}):
                self.assertFalse(C.paged_read_available())
                self.assertFalse(any(x["paged_read_available"] for x in C.catalogue()))
                entry=json.loads(preview("kimi-code").text)["mcpServers"][C.SERVER_NAME]
                self.assertEqual(set(entry["enabledTools"]),{"list_cases","read_file"})
                self.assertIn("ещё не подключено",C.onboarding_copy()["limits"])

    def test_no_false_client_isolation_claim(self):
        for client in ("claude-desktop","claude-code","cursor"):
            e=preview(client,"metadata")
            self.assertIn("не ограничивает",e.notice)
            self.assertFalse(e.independent_server_grant)

    def test_reject_arbitrary_commands_and_ambiguous_path(self):
        for bad in ("python",r"C:\Other\CourtMonitor.exe",r"C:\CourtMonitor-commercial\Other.exe",
                    r"\\host\share\CourtMonitor-commercial\CourtMonitor.exe",
                    r"C:\Other\..\CourtMonitor-commercial\CourtMonitor.exe",
                    r"C:\%USERPROFILE%\CourtMonitor-commercial\CourtMonitor.exe",
                    LAUNCHER+"\nother",LAUNCHER+" --mcp"):
            with self.assertRaises(ValueError):
                C.preview_local("claude-desktop",bad,"documents",consent_to_preview=True,acknowledge_shared_grant=True)

    def test_cyrillic_space_path_and_preview_without_binary(self):
        not_installed = r"Z:\Путь Фикстура\CourtMonitor-commercial\CourtMonitor.exe"
        with mock.patch("pathlib.Path.exists", side_effect=AssertionError("no filesystem check")):
            p=C.preview_local("gemini-cli",not_installed,"documents",consent_to_preview=True,acknowledge_shared_grant=True)
        self.assertEqual(json.loads(p.text)["mcpServers"][C.SERVER_NAME]["command"],not_installed)
        # Preview alone is not installation/readiness proof; actual binary
        # validation must come from the trusted application at integration.
        self.assertFalse(p.independent_server_grant)

    def test_remove_exact_json_entry_preserves_other_config(self):
        p=preview("claude-desktop"); own=json.loads(p.text)["mcpServers"][C.SERVER_NAME]
        cfg={"mcpServers":{C.SERVER_NAME:own,"other":{"command":"fixture"}},"unrelated":True}
        out=C.remove_exact_json_entry(cfg,p)
        self.assertIn(C.SERVER_NAME,cfg["mcpServers"])
        self.assertEqual(out,{"mcpServers":{"other":{"command":"fixture"}},"unrelated":True})
        cfg["mcpServers"][C.SERVER_NAME]={"command":"changed"}
        with self.assertRaises(ValueError):C.remove_exact_json_entry(cfg,p)

class FutureAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.session="fixture-session-a"
        self.binding=C.VerifiedBinding("kimi-code","fixture-grant",self.session)
        self.grants={"fixture-grant":C.ClientGrant("kimi-code","fixture-grant",self.session,"documents",True)}
    def allowed(self,tool="read_file",**kw):
        args={"binding":self.binding,"lookup":self.grants.get,"live_session_tag":self.session,
              "global_scope":"documents","licensed":True,"tool":tool};args.update(kw)
        return C.candidate_admit(**args)

    def test_existing_read_boundary(self):
        for tool in P.METADATA|P.DOCUMENTS:self.assertTrue(self.allowed(tool))
        for tool in (*P.CONSULTANT,"save_document","prepare_mos_document","app_restart","file_read"):
            self.assertFalse(self.allowed(tool))

    def test_identity_not_tool_args_or_client_label(self):
        for b in ("kimi-code",{"client_key":"kimi-code"},C.VerifiedBinding("cursor","fixture-grant",self.session)):
            self.assertFalse(self.allowed(binding=b))

    def test_global_scope_cannot_be_broadened(self):
        self.assertTrue(self.allowed("list_cases",global_scope="metadata"))
        self.assertFalse(self.allowed(global_scope="metadata"))
        self.assertFalse(self.allowed("list_cases",global_scope="off"))
        self.grants["fixture-grant"]=C.ClientGrant("kimi-code","fixture-grant",self.session,"metadata",True)
        self.assertFalse(self.allowed())
        self.assertTrue(self.allowed("list_cases"))

    def test_revoke_rechecked_mid_session(self):
        self.assertTrue(self.allowed())
        self.grants["fixture-grant"]=C.ClientGrant("kimi-code","fixture-grant",self.session,"documents",False)
        self.assertFalse(self.allowed())
        del self.grants["fixture-grant"]
        self.assertFalse(self.allowed())

    def test_account_change_and_license_refusal(self):
        self.assertFalse(self.allowed(live_session_tag="fixture-session-b"))
        self.assertFalse(self.allowed(licensed=False))
        self.assertFalse(self.allowed(licensed=1))

    def test_two_clients_distinct_grants_and_revoke_one(self):
        other=C.VerifiedBinding("gemini-cli","fixture-other",self.session)
        self.grants["fixture-other"]=C.ClientGrant("gemini-cli","fixture-other",self.session,"metadata",True)
        self.assertTrue(self.allowed())
        self.assertTrue(self.allowed("list_cases",binding=other))
        self.assertFalse(self.allowed(binding=other))
        self.grants["fixture-grant"]=C.ClientGrant("kimi-code","fixture-grant",self.session,"documents",False)
        self.assertFalse(self.allowed())
        self.assertTrue(self.allowed("list_cases",binding=other))

    def test_reconnect_after_account_change_requires_new_grant(self):
        self.assertTrue(self.allowed())
        new_session="fixture-session-b"
        self.assertFalse(self.allowed(live_session_tag=new_session))
        fresh=C.VerifiedBinding("kimi-code","fixture-renewed",new_session)
        self.assertFalse(self.allowed(binding=fresh,live_session_tag=new_session))
        self.grants["fixture-renewed"]=C.ClientGrant("kimi-code","fixture-renewed",new_session,"documents",True)
        self.assertTrue(self.allowed(binding=fresh,live_session_tag=new_session))
        self.assertFalse(self.allowed(live_session_tag=new_session))

    def test_unknown_and_malformed_fail_closed(self):
        self.assertFalse(self.allowed(binding=C.VerifiedBinding("chatgpt","fixture-grant",self.session)))
        self.assertFalse(self.allowed(global_scope=[]))
        self.assertFalse(self.allowed(binding=C.VerifiedBinding([],"fixture-grant",self.session)))
        def fail(_):raise RuntimeError("fixture lookup unavailable")
        self.assertFalse(self.allowed(lookup=fail))

if __name__=="__main__":unittest.main(verbosity=2)
