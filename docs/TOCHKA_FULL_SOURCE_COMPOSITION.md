# Complete synthetic Tochka source composition

Parent 2d2c882600f0746e477714e5d9c9d3b96c5fcc5c. Select exactly:
- 9 fiscal admission/evidence/closed read-only queue files from 8176cac55376c1c4aa20c810ded96810b0684fd0;
- 5 buyer isolated preview files from 3c3bbbf58a1dc56ffd5b34462ec3976abd411749;
- 4 standalone adapter preflight files from b209cec9b0d77b8ea45330daad64fe3f933f0205.

All five modified buyer paths have identical old base and current parent
blob SHA before replacement. The other 13 are new; no wholesale branch
merge. Strict transport, signed inbox, durable settlement, canonical
storage, authorization logic and app startup source are not replaced.
The separately pending P0 guard must be transplanted onto the newest
buyer source, not replace it; this candidate is not rollout authorization.

The retailer's active SBP and configured cashbox are read-only admission,
not fiscal policy approval or registered receipt proof. The fiscal
classifier and static review queue remain synthetic pure projection,
not authority to populate the typed final receipt registry or credit.
The buyer's local confirmation/order page is explicitly non-payable,
no QR or external URL and no client-return settlement; real provider
calls remain fenced. The adapter gate offers fixed read-only capability
checks and no CLI network mode or permission to create payments.
No production route/job/service is introduced.

Actual isolated verification: 72 exact staged raw Git blobs checked again
after tests, plus a new test module. Python 216/216 distinct selected
tests across strict transport, wire, order evidence, durable ledger,
RS256 inbox, worker, preflight, fiscal evidence/admission/queue,
buyer and adapter gate; 12/12 standalone Node browser-cabinet scenarios.
The two new targeted integration tests prove that even a successful
synthetic retailer/receipt/queue outcome cannot substitute for typed bank
or independently typed fiscal proof; and that the actual Flask buyer
fixture remains non-payable and does not mount any Tochka/inbox/fiscal
queue routes. Full real Flask 3.1.3, Werkzeug 3.1.9, cryptography 50.0.2,
Node 24.24.0, native SQLite; no Flask/Werkzeug stubs this run. Real
Flask test client login, password hash and synthetic cookie/CSRF paths
exercised. Network sockets and external processes blocked by audit
except the exact local Node test; nonfixture write/SQLite paths denied.
First harness blocked own Node stdin/out pipe, not product failure;
only FIFO writes to exact test subprocess permitted on repeat.
All fixture databases cleaned. No bank, merchant secret, live credentials,
real DB/service, production migration/route activation, installer,
main, GitHub Actions or user D: access. Stage stored only small source
files on the cloud, not copied to the user PC.

Still outstanding: production authenticated receipt acquisition,
merchant fiscal policy, secure real worker authority and multi-order
operations, P0 legacy route/credential guard, authorized sandbox payment,
deployment/rollback and formal acceptance.
