// Reference content shown in Governance and Platform. It restates the design documents; it is not read from SAP.

export const TEST_SCENARIOS = [
  { n: 1, scenario: "Normal GL balance", test: "test_balances_period_1, test_balances_period_2", expected: "Bank opening 10,000.00, closing 11,000.00 then 6,100.00; debits = credits = 10,505.00" },
  { n: 2, scenario: "Unexpected GL movement", test: "test_movements_and_significance", expected: "Utilities +980.00 (+490.0%); five accounts beyond threshold" },
  { n: 3, scenario: "Missing accounting data", test: "test_completeness_checks", expected: "DQ-01 and DQ-02 for a document missing one line of 40.00" },
  { n: 4, scenario: "Multiple currencies", test: "test_currencies_are_never_added_together, test_currency_precision", expected: "EUR 3,250.00 and USD 600.00 reported separately; JPY rounds to 0 decimals" },
  { n: 5, scenario: "Debit and credit sign handling", test: "test_balances_period_1", expected: "Payables -200.00; revenue movement -1,000.00" },
  { n: 6, scenario: "Unreconciled item", test: "test_clearing_items, test_subledger_to_gl", expected: "Clearing item -300.00 aged 31 days; AP difference 60.00 explained by one item" },
  { n: 7, scenario: "Cleared item", test: "test_cleared_item_is_excluded_after_clearing_date", expected: "Open the day before clearing, not open on the clearing date" },
  { n: 8, scenario: "Overdue receivable", test: "test_receivables_ageing", expected: "3,000.00 overdue 10 days, 80.0% of 3,750.00" },
  { n: 9, scenario: "Overdue payable", test: "test_payables_ageing", expected: "60.00 overdue 8 days of 1,275.00" },
  { n: 10, scenario: "Period-end close delay", test: "test_close_status, test_recurring_bottleneck", expected: "40.0% complete, two overdue, one blocked; one recurring bottleneck" },
  { n: 11, scenario: "Missing close-task information", test: "test_missing_close_data_is_reported_not_assumed", expected: "No progress figure, explicit message" },
  { n: 12, scenario: "Duplicate accounting reference", test: "test_unusual_postings", expected: "Two documents flagged by UP-05" },
  { n: 13, scenario: "Incorrect fiscal period", test: "test_unusual_postings, test_completeness_checks", expected: "UP-06 and DQ-03 for one document" },
  { n: 14, scenario: "Inconsistent source data", test: "test_completeness_checks, test_planted_scenarios_are_detected", expected: "Totals and line items differ by 40.00; subledger item without GL document" },
  { n: 15, scenario: "Cash flow estimate with incomplete payment history", test: "test_expected_inflows", expected: "Customer without history dated at medium confidence; 3,000.00 overdue left undated" },
];

export const ECC_CATALOGUE = [
  { read: "Company codes", content: "Code, name, local currency, country", used: "All agents", candidates: "T001", caveat: "Company codes in pilot scope" },
  { read: "GL accounts", content: "Account, name, type, group, open-item flag, reconciliation type", used: "GL, reconciliation, working capital", candidates: "SKA1, SKB1, SKAT", caveat: "Chart of accounts and account groups" },
  { read: "Period totals", content: "Debit and credit totals per account and period, balance carried forward", used: "Balances, movements", candidates: "GLT0 (classic GL) or FAGLFLEXT (New GL); BAPI_GL_* balance BAPIs", caveat: "Classic or New GL; ledgers; function names in the client system" },
  { read: "Line items and document headers", content: "Document, line, account, amounts, dates, cost centre, profit centre, partner, clearing data, user, reference", used: "Drill-down, unusual postings, cost centres, intercompany", candidates: "BKPF, BSEG, BSIS, BSAS", caveat: "Volume and access method; how manual postings are identified" },
  { read: "Customer items", content: "Open and cleared items with due and clearing dates", used: "Ageing, inflow estimate, subledger to GL", candidates: "BSID, BSAD; BAPI_AR_ACC_GETOPENITEMS", caveat: "Special GL items; shared contract with O2C" },
  { read: "Supplier items", content: "Open and cleared items with due and clearing dates", used: "Ageing, outflow estimate, subledger to GL", candidates: "BSIK, BSAK; BAPI_AP_ACC_GETOPENITEMS", caveat: "Payment blocks and terms; shared contract with P2P" },
  { read: "Cost and profit centres", content: "Identifier and name", used: "Cost centre analysis", candidates: "CSKS, CSKT, CEPC", caveat: "Controlling area" },
  { read: "Posting periods and calendar", content: "Fiscal year variant, open periods, working days", used: "Period bounds, close due dates", candidates: "T001B, T009, T009B; factory calendar", caveat: "Fiscal year variant and special periods" },
  { read: "Exchange rates", content: "Rate by type, currency pair and date", used: "Intercompany comparison only", candidates: "TCURR; BAPI_EXCHANGERATE_GETDETAIL", caveat: "Approved rate type and translation method" },
  { read: "Close tasks", content: "Task, owner, due date, status, dependencies", used: "Financial Close agent", candidates: "Closing Cockpit or Schedule Manager, if used", caveat: "May live outside SAP; source system unknown" },
];

export const INTEGRATION_OPTIONS = [
  { option: "RFC and BAPI calls", fit: "Good for open items, balances and single documents", depends: "RFC user, authorisations, network path", risk: "Line-item volume; limited fields on some BAPIs" },
  { option: "SAP Gateway OData", fit: "Good if Gateway is installed and services exist or can be built", depends: "Gateway component, custom services for FI line items", risk: "Custom ABAP likely" },
  { option: "Scheduled extracts to a staging store", fit: "Good for line items, totals and history", depends: "Extract jobs or an existing data warehouse feed", risk: "Data latency during close" },
  { option: "Enterprise middleware or SAP Integration Suite", fit: "Good if already licensed and operated", depends: "Existing platform and team", risk: "Not assumed available" },
  { option: "IDoc", fit: "Poor fit for period analysis reads", depends: "None", risk: "Event-oriented" },
];
