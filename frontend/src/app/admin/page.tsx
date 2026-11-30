"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";

type AdminProfile = { email?: string; role?: string };
type AdminAccount = {
  accountId: number;
  userId: number;
  email: string;
  name: string;
  currency: string;
  balance: string;
  realizedPnl: string;
};
type AdminPosition = {
  id: number;
  symbol: string;
  status: string;
  direction: "BUY" | "SELL";
  volume: string;
  entryPrice: string;
  exitPrice: string | null;
  commission: string;
  netPnl: string;
  openedAt: string | null;
  closedAt: string | null;
};
type LedgerEntry = {
  id: number;
  type: string;
  amount: string;
  balanceAfter: string;
  createdAt: string;
};
type AuditEntry = {
  id: number;
  adminUserId: number;
  entityType: string;
  entityId: number;
  action: string;
  reason: string;
  createdAt: string;
};
type AccountHistory = {
  positions: AdminPosition[];
  ledger: LedgerEntry[];
  auditTrail: AuditEntry[];
};
type EditForm = {
  direction: "BUY" | "SELL";
  volume: string;
  entryPrice: string;
  exitPrice: string;
  commission: string;
  netPnl: string;
  openedAt: string;
  closedAt: string;
  reason: string;
};

const API = process.env.NEXT_PUBLIC_API_URL || "https://mt5-76i7.onrender.com";

async function apiRequest<T>(token: string, path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...(options.headers || {}),
    },
  });
  if (!response.ok) {
    const payload = await response.json() as { detail?: unknown };
    const message = typeof payload.detail === "string" ? payload.detail : `Request failed (${response.status}).`;
    throw new Error(message);
  }
  return await response.json() as T;
}

function money(value: string) {
  return Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function dateLabel(value: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString("sv-SE", { hourCycle: "h23" }).replace(/-/g, ".");
}

function toLocalDateTime(value: string | null) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export default function AdminPage() {
  const [token, setToken] = useState("");
  const [access, setAccess] = useState<"checking" | "unauthenticated" | "not-admin" | "ready" | "error">("checking");
  const [profileEmail, setProfileEmail] = useState("");
  const [accounts, setAccounts] = useState<AdminAccount[]>([]);
  const [selectedAccountId, setSelectedAccountId] = useState<number | null>(null);
  const [history, setHistory] = useState<AccountHistory | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [saving, setSaving] = useState(false);
  const [balanceDirection, setBalanceDirection] = useState<"ADD" | "SUBTRACT">("ADD");
  const [balanceAmount, setBalanceAmount] = useState("");
  const [balanceReason, setBalanceReason] = useState("");
  const [editingPosition, setEditingPosition] = useState<AdminPosition | null>(null);
  const [editForm, setEditForm] = useState<EditForm | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function initialize() {
      const savedToken = localStorage.getItem("aurum_token");
      if (!savedToken) {
        setAccess("unauthenticated");
        return;
      }
      setToken(savedToken);
      const profile = await apiRequest<AdminProfile>(savedToken, "/api/account");
      if (cancelled) return;
      setProfileEmail(profile.email ?? "");
      if (profile.role !== "admin") {
        setAccess("not-admin");
        return;
      }
      const nextAccounts = await apiRequest<AdminAccount[]>(savedToken, "/api/admin/accounts");
      if (cancelled) return;
      setAccounts(nextAccounts);
      setLoadingHistory(nextAccounts.length > 0);
      setSelectedAccountId(nextAccounts[0]?.accountId ?? null);
      setAccess("ready");
    }

    void initialize().catch((reason: unknown) => {
      if (cancelled) return;
      setError(reason instanceof Error ? reason.message : "Unable to verify admin access.");
      setAccess("error");
    });

    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (access !== "ready" || !token || selectedAccountId === null) return;
    let cancelled = false;

    void apiRequest<AccountHistory>(token, `/api/admin/accounts/${selectedAccountId}/history`)
      .then((nextHistory) => {
        if (!cancelled) setHistory(nextHistory);
      })
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Unable to load account history.");
      })
      .finally(() => {
        if (!cancelled) setLoadingHistory(false);
      });

    return () => { cancelled = true; };
  }, [access, selectedAccountId, token]);

  async function reloadSelectedAccount() {
    if (!token) return;
    const nextAccounts = await apiRequest<AdminAccount[]>(token, "/api/admin/accounts");
    setAccounts(nextAccounts);
    if (selectedAccountId !== null) {
      const nextHistory = await apiRequest<AccountHistory>(token, `/api/admin/accounts/${selectedAccountId}/history`);
      setHistory(nextHistory);
    }
  }

  async function adjustBalance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (selectedAccountId === null) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const result = await apiRequest<{ balance: string; adjustment: string }>(
        token,
        `/api/admin/accounts/${selectedAccountId}/balance-adjustments`,
        {
          method: "POST",
          body: JSON.stringify({
            direction: balanceDirection,
            amount: balanceAmount,
            reason: balanceReason,
          }),
        },
      );
      setNotice(`Balance updated to ${money(result.balance)} ${accounts.find((item) => item.accountId === selectedAccountId)?.currency ?? "USD"}.`);
      setBalanceAmount("");
      setBalanceReason("");
      await reloadSelectedAccount();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to adjust balance.");
    } finally {
      setSaving(false);
    }
  }

  function startEditing(position: AdminPosition) {
    setEditingPosition(position);
    setEditForm({
      direction: position.direction,
      volume: position.volume,
      entryPrice: position.entryPrice,
      exitPrice: position.exitPrice ?? "",
      commission: position.commission,
      netPnl: position.netPnl,
      openedAt: toLocalDateTime(position.openedAt),
      closedAt: toLocalDateTime(position.closedAt),
      reason: "",
    });
    setError("");
    setNotice("");
  }

  async function saveHistoryEdit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editingPosition || !editForm) return;
    const openedAt = new Date(editForm.openedAt);
    const closedAt = new Date(editForm.closedAt);
    if (Number.isNaN(openedAt.getTime()) || Number.isNaN(closedAt.getTime())) {
      setError("Enter valid open and close dates.");
      return;
    }

    setSaving(true);
    setError("");
    setNotice("");
    try {
      await apiRequest(token, `/api/admin/positions/${editingPosition.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          direction: editForm.direction,
          volume: editForm.volume,
          entry_price: editForm.entryPrice,
          exit_price: editForm.exitPrice,
          commission: editForm.commission,
          net_pnl: editForm.netPnl,
          opened_at: openedAt.toISOString(),
          closed_at: closedAt.toISOString(),
          reason: editForm.reason,
        }),
      });
      setNotice(`History entry #${editingPosition.id} updated; the balance was reconciled and the change audited.`);
      setEditingPosition(null);
      setEditForm(null);
      await reloadSelectedAccount();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to update history.");
    } finally {
      setSaving(false);
    }
  }

  const selectedAccount = accounts.find((item) => item.accountId === selectedAccountId);

  return (
    <main className="min-h-screen bg-[#f4f6f8] px-4 py-5 text-[#17191c] sm:px-6">
      <div className="mx-auto max-w-6xl">
        <header className="mb-6 flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-semibold uppercase tracking-wide text-[#397fc8]">Meta Trader Ghost</p>
            <h1 className="mt-1 text-2xl font-bold">Admin panel</h1>
            <p className="mt-1 text-sm text-[#68717b]">Manage paper accounts and maintain an audit trail.</p>
          </div>
          <Link href="/" className="rounded-lg border border-[#d6dbe0] bg-white px-3 py-2 text-sm font-semibold text-[#343a40]">Dashboard</Link>
        </header>

        {access === "checking" && <p className="rounded-lg bg-white p-5 text-sm text-[#68717b]">Checking administrator access…</p>}
        {access === "unauthenticated" && (
          <section className="rounded-xl border border-[#e1e5e9] bg-white p-5">
            <h2 className="font-semibold">Sign in to the dashboard first</h2>
            <p className="mt-2 text-sm text-[#68717b]">This panel uses the account session already stored by the trading dashboard. Open the dashboard in this browser, then return here.</p>
          </section>
        )}
        {access === "not-admin" && (
          <section className="rounded-xl border border-[#e1e5e9] bg-white p-5">
            <h2 className="font-semibold">This account is not an administrator</h2>
            <p className="mt-2 text-sm text-[#68717b]">Promote the intended account manually in the Supabase SQL editor. This session is signed in as <strong>{profileEmail || "an account whose email is unavailable"}</strong>.</p>
            {profileEmail && <pre className="mt-4 overflow-x-auto rounded-lg bg-[#f3f5f7] p-4 text-sm"><code>{`UPDATE public.users SET role = 'admin' WHERE email = '${profileEmail.replace(/'/g, "''")}';`}</code></pre>}
            <p className="mt-3 text-xs text-[#68717b]">After running the statement, reload this page. Admin privileges cannot be granted from the app.</p>
          </section>
        )}
        {access === "error" && (
          <section role="alert" className="rounded-xl border border-red-200 bg-white p-5 text-sm text-red-700">{error}</section>
        )}

        {access === "ready" && (
          <>
            <section className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(320px,0.8fr)]">
              <div className="rounded-xl border border-[#e1e5e9] bg-white p-4 sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="font-semibold">Account</h2>
                    <p className="mt-1 text-sm text-[#68717b]">{selectedAccount?.email ?? "No account selected"}</p>
                  </div>
                  <select
                    aria-label="Select account"
                    value={selectedAccountId ?? ""}
                    onChange={(event) => {
                      setHistory(null);
                      setLoadingHistory(true);
                      setError("");
                      setSelectedAccountId(event.target.value ? Number(event.target.value) : null);
                    }}
                    className="min-w-[180px] rounded-lg border border-[#d6dbe0] bg-white px-3 py-2 text-sm"
                  >
                    {accounts.map((account) => <option key={account.accountId} value={account.accountId}>Account #{account.accountId} · {account.name}</option>)}
                  </select>
                </div>
                {selectedAccount && (
                  <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3">
                    <div className="rounded-lg bg-[#f5f7f9] p-3"><p className="text-xs text-[#68717b]">Balance</p><p className="mt-1 font-semibold tabular-nums">{money(selectedAccount.balance)} {selectedAccount.currency}</p></div>
                    <div className="rounded-lg bg-[#f5f7f9] p-3"><p className="text-xs text-[#68717b]">Realized P/L</p><p className="mt-1 font-semibold tabular-nums">{money(selectedAccount.realizedPnl)} {selectedAccount.currency}</p></div>
                    <div className="rounded-lg bg-[#f5f7f9] p-3"><p className="text-xs text-[#68717b]">User ID</p><p className="mt-1 font-semibold tabular-nums">{selectedAccount.userId}</p></div>
                  </div>
                )}
              </div>

              <form onSubmit={adjustBalance} className="rounded-xl border border-[#e1e5e9] bg-white p-4 sm:p-5">
                <h2 className="font-semibold">Balance adjustment</h2>
                <p className="mt-1 text-sm text-[#68717b]">Adjustments are recorded in the account ledger and audit trail.</p>
                <div className="mt-4 grid grid-cols-[130px_minmax(0,1fr)] gap-3">
                  <select value={balanceDirection} onChange={(event) => setBalanceDirection(event.target.value as "ADD" | "SUBTRACT")} className="rounded-lg border border-[#d6dbe0] bg-white px-3 py-2 text-sm">
                    <option value="ADD">Add</option>
                    <option value="SUBTRACT">Subtract</option>
                  </select>
                  <input aria-label="Adjustment amount" type="number" min="0.01" step="0.01" required value={balanceAmount} onChange={(event) => setBalanceAmount(event.target.value)} placeholder="Amount" className="min-w-0 rounded-lg border border-[#d6dbe0] px-3 py-2 text-sm" />
                </div>
                <input aria-label="Balance adjustment reason" required minLength={1} maxLength={500} value={balanceReason} onChange={(event) => setBalanceReason(event.target.value)} placeholder="Reason for adjustment" className="mt-3 w-full rounded-lg border border-[#d6dbe0] px-3 py-2 text-sm" />
                <button disabled={saving || !selectedAccount} className="mt-3 rounded-lg bg-[#2878c7] px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">{saving ? "Saving…" : "Apply adjustment"}</button>
              </form>
            </section>

            {error && <p role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>}
            {notice && <p role="status" className="mt-4 rounded-lg border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-800">{notice}</p>}

            <section className="mt-5 rounded-xl border border-[#e1e5e9] bg-white">
              <div className="border-b border-[#e6e9ec] px-4 py-4 sm:px-5">
                <h2 className="font-semibold">Trade history</h2>
                <p className="mt-1 text-sm text-[#68717b]">Only closed positions can be corrected. Balance changes from profit corrections are reconciled automatically.</p>
              </div>
              {loadingHistory && <p className="px-5 py-5 text-sm text-[#68717b]">Loading account records…</p>}
              {!loadingHistory && history && history.positions.length === 0 && <p className="px-5 py-5 text-sm text-[#68717b]">No position history for this account.</p>}
              {!loadingHistory && history?.positions.map((position) => (
                <article key={position.id} className="flex flex-wrap items-center justify-between gap-3 border-b border-[#edf0f2] px-4 py-4 last:border-b-0 sm:px-5">
                  <div className="min-w-0">
                    <p className="font-semibold">
                      {position.symbol} · <span className={position.direction === "BUY" ? "text-[#347fc2]" : "text-[#b64c49]"}>{position.direction} {position.volume}</span>
                      <span className={`ml-2 rounded-full px-2 py-0.5 text-[10px] ${position.status === "CLOSED" ? "bg-[#edf2f6] text-[#5b6670]" : "bg-green-50 text-green-700"}`}>{position.status}</span>
                    </p>
                    <p className="mt-1 text-sm text-[#68717b]">{position.entryPrice} → {position.exitPrice ?? "—"} · {dateLabel(position.openedAt)} — {dateLabel(position.closedAt)}</p>
                  </div>
                  <div className="flex items-center gap-3">
                    <strong className={`tabular-nums ${Number(position.netPnl) >= 0 ? "text-[#347fc2]" : "text-[#b64c49]"}`}>{money(position.netPnl)}</strong>
                    {position.status === "CLOSED" && <button onClick={() => startEditing(position)} className="rounded-lg border border-[#d6dbe0] px-3 py-1.5 text-sm font-semibold">Edit</button>}
                  </div>
                </article>
              ))}
            </section>

            <section className="mt-5 grid gap-5 lg:grid-cols-2">
              <div className="rounded-xl border border-[#e1e5e9] bg-white">
                <div className="border-b border-[#e6e9ec] px-4 py-4"><h2 className="font-semibold">Account ledger</h2></div>
                {history?.ledger.length ? history.ledger.map((entry) => (
                  <article key={entry.id} className="flex items-center justify-between gap-3 border-b border-[#edf0f2] px-4 py-3 last:border-b-0">
                    <div><p className="text-sm font-semibold">{entry.type}</p><p className="text-xs text-[#68717b]">{dateLabel(entry.createdAt)}</p></div>
                    <div className="text-right"><p className={`text-sm font-semibold tabular-nums ${Number(entry.amount) < 0 ? "text-[#b64c49]" : "text-[#347fc2]"}`}>{money(entry.amount)}</p><p className="text-xs text-[#68717b]">Balance {money(entry.balanceAfter)}</p></div>
                  </article>
                )) : <p className="px-4 py-4 text-sm text-[#68717b]">No ledger entries.</p>}
              </div>

              <div className="rounded-xl border border-[#e1e5e9] bg-white">
                <div className="border-b border-[#e6e9ec] px-4 py-4"><h2 className="font-semibold">Admin audit trail</h2></div>
                {history?.auditTrail.length ? history.auditTrail.map((entry) => (
                  <article key={entry.id} className="border-b border-[#edf0f2] px-4 py-3 last:border-b-0">
                    <div className="flex items-center justify-between gap-3"><p className="text-sm font-semibold">{entry.action} · {entry.entityType} #{entry.entityId}</p><time className="shrink-0 text-xs text-[#68717b]">{dateLabel(entry.createdAt)}</time></div>
                    <p className="mt-1 text-sm text-[#68717b]">{entry.reason} · Admin user #{entry.adminUserId}</p>
                  </article>
                )) : <p className="px-4 py-4 text-sm text-[#68717b]">No admin changes recorded.</p>}
              </div>
            </section>
          </>
        )}

        {editingPosition && editForm && (
          <div className="fixed inset-0 z-20 flex items-end justify-center bg-black/50 p-0 sm:items-center sm:p-4">
            <form onSubmit={saveHistoryEdit} className="max-h-[92vh] w-full max-w-2xl overflow-y-auto rounded-t-2xl bg-white p-5 sm:rounded-2xl">
              <div className="mb-4 flex items-start justify-between gap-4">
                <div><h2 className="text-lg font-bold">Edit closed position #{editingPosition.id}</h2><p className="text-sm text-[#68717b]">All changes are recorded with your reason.</p></div>
                <button type="button" onClick={() => { setEditingPosition(null); setEditForm(null); }} className="text-sm font-semibold text-[#68717b]">Cancel</button>
              </div>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                <label className="text-xs text-[#68717b]">Direction<select value={editForm.direction} onChange={(event) => setEditForm({ ...editForm, direction: event.target.value as "BUY" | "SELL" })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] bg-white px-2 py-2 text-sm text-[#17191c]"><option value="BUY">Buy</option><option value="SELL">Sell</option></select></label>
                <label className="text-xs text-[#68717b]">Volume<input required type="number" min="0.01" max="100" step="0.01" value={editForm.volume} onChange={(event) => setEditForm({ ...editForm, volume: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
                <label className="text-xs text-[#68717b]">Commission<input required type="number" min="0" step="0.01" value={editForm.commission} onChange={(event) => setEditForm({ ...editForm, commission: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
                <label className="text-xs text-[#68717b]">Entry price<input required type="number" min="0.00001" step="0.00001" value={editForm.entryPrice} onChange={(event) => setEditForm({ ...editForm, entryPrice: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
                <label className="text-xs text-[#68717b]">Exit price<input required type="number" min="0.00001" step="0.00001" value={editForm.exitPrice} onChange={(event) => setEditForm({ ...editForm, exitPrice: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
                <label className="text-xs text-[#68717b]">Net P/L<input required type="number" step="0.01" value={editForm.netPnl} onChange={(event) => setEditForm({ ...editForm, netPnl: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
                <label className="text-xs text-[#68717b]">Opened at<input required type="datetime-local" value={editForm.openedAt} onChange={(event) => setEditForm({ ...editForm, openedAt: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
                <label className="text-xs text-[#68717b]">Closed at<input required type="datetime-local" value={editForm.closedAt} onChange={(event) => setEditForm({ ...editForm, closedAt: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-2 py-2 text-sm text-[#17191c]" /></label>
              </div>
              <label className="mt-3 block text-xs text-[#68717b]">Reason<input required minLength={1} maxLength={500} value={editForm.reason} onChange={(event) => setEditForm({ ...editForm, reason: event.target.value })} className="mt-1 w-full rounded-lg border border-[#d6dbe0] px-3 py-2 text-sm text-[#17191c]" /></label>
              {error && <p role="alert" className="mt-3 text-sm text-red-700">{error}</p>}
              <button disabled={saving} className="mt-4 rounded-lg bg-[#2878c7] px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">{saving ? "Saving…" : "Save audited correction"}</button>
            </form>
          </div>
        )}
      </div>
    </main>
  );
}
