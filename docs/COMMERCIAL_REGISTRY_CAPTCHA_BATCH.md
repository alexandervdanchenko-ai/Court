# Commercial registry CAPTCHA status read budget

Source 2da2962f: CasesTab._refresh previously loops all db.cases() through case_status. Each call SELECTs all captcha_requests and the case's last_ok; 2N SELECTs and repeated JSON parsing, even empty queue. The registry snapshot already has last_ok. All cases must remain represented, not only visible rows, because captcha_case_ids(site) resumes hidden cases too.

This change uses one ordered SELECT and an in-memory typed-ID map per refresh (no persistent cache), preserves first blocking site else first matching site, original safe public fields and last_ok override, exact input order. Invalid queue/snapshot or old center falls back to isolated legacy reads; no CAPTCHA permission, solving, checkpoint, notification, state or network changes.

Synthetic native tests compare entire output and SQL trace counts at 170 and 500 cases, including priority, int/string identity, missing status, privacy, no writes, corrupt-row fallback. Target 340/1000 SELECTs -> 1 (already loaded cases excluded; no limits). Wall time printed as measurement only, not a threshold. Existing CAPTCHA center/integration tests remain relevant. No actual legal data or service requests.
