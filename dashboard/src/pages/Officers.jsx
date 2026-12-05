import React, { useEffect, useMemo, useState } from 'react';
import { Copy, KeyRound, Link2, Pencil, Plus, RefreshCcw, ShieldOff, Trash2, UserCheck, UserX } from 'lucide-react';
import DataTable from '../components/DataTable';
import { Button, Field, Input, SearchInput, Select } from '../components/controls';
import { ConfirmDialog, Modal } from '../components/overlays';
import { Card, CardHeader, LevelBadge, TelegramBadge } from '../components/ui';
import { ErrorState, InlineAlert, LoadingBlock } from '../components/feedback';
import { useToast } from '../components/Toast';
import { useFetch } from '../hooks/useFetch';
import { DepartmentApi, DesignationApi, LinkApi, OfficerApi, apiErrorMessage } from '../services/apiV2';

const LEVELS = [1, 2, 3, 4];
const SCOPES = ['district', 'block', 'ward', 'village'];

const EMPTY_FORM = {
  full_name: '', designation: '', department_id: '', level: 1, employee_code: '',
  mobile: '', email: '', jurisdiction_type: 'ward', jurisdiction_value: '',
  reports_to_id: '', available: true, active: true,
};

function OfficerForm({ open, initial, departments, peers, busy, onClose, onSave }) {
  const [form, setForm] = useState(EMPTY_FORM);
  const [error, setError] = useState('');
  const [posts, setPosts] = useState([]);

  useEffect(() => {
    if (!open || !form.department_id) { setPosts([]); return undefined; }
    let cancelled = false;
    DesignationApi.list(form.department_id)
      .then((rows) => { if (!cancelled) setPosts((rows || []).filter((row) => row.active)); })
      .catch(() => { if (!cancelled) setPosts([]); });
    return () => { cancelled = true; };
  }, [open, form.department_id]);

  useEffect(() => {
    if (!open) return;
    setForm(initial ? {
      full_name: initial.full_name || '', designation: initial.designation || '',
      department_id: initial.department_id || '', level: initial.level || 1,
      employee_code: initial.employee_code || '', mobile: initial.mobile || '',
      email: initial.email || '', jurisdiction_type: initial.jurisdiction_type || 'ward',
      jurisdiction_value: initial.jurisdiction_value || '',
      reports_to_id: initial.reports_to_id || '',
      available: initial.available ?? true, active: initial.active ?? true,
      radius_km: initial.location?.radius_km ?? '',
    } : EMPTY_FORM);
    setError('');
  }, [open, initial]);

  const set = (patch) => setForm((current) => ({ ...current, ...patch }));
  const sameDepartment = peers.filter((officer) =>
    !form.department_id || officer.department_id === form.department_id);
  const postLevel = posts.find((post) => post.name === form.designation)?.level;

  const submit = () => {
    if (form.full_name.trim().length < 2) { setError('Full name is required'); return; }
    if (!form.department_id) { setError('Select a department'); return; }
    const { radius_km: radiusKm, ...rest } = form;
    const body = { ...rest, level: Number(form.level),
      reports_to_id: form.reports_to_id || null,
      jurisdiction_value: form.jurisdiction_value.trim() };
    if (initial?.location) {
      const radius = Number(radiusKm);
      if (!(radius >= 0.5 && radius <= 50)) {
        setError('Coverage radius must be between 0.5 and 50 km'); return;
      }
      body.radius_km = radius;
    }
    setError('');
    onSave(body);
  };

  return (
    <Modal open={open} onClose={onClose} width="max-w-3xl"
      title={initial ? 'Edit officer' : 'Add officer'}
      subtitle="Jurisdiction decides which complaints this officer receives."
      footer={(
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button loading={busy} onClick={submit}>{initial ? 'Save changes' : 'Create officer'}</Button>
        </>
      )}>
      <div className="space-y-3">
        {error && <InlineAlert tone="danger">{error}</InlineAlert>}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field label="Full name" required>
            <Input value={form.full_name} onChange={(e) => set({ full_name: e.target.value })}
              placeholder="e.g. Rakesh Verma" />
          </Field>
          <Field label="Department" required>
            <Select value={form.department_id}
              onChange={(e) => set({ department_id: e.target.value, designation: '', reports_to_id: '' })}>
              <option value="">Select department…</option>
              {departments.map((dept) => (
                <option key={dept.id} value={dept.id}>{dept.name}</option>
              ))}
            </Select>
          </Field>
          <Field label="Designation"
            hint={postLevel ? `Maps to L${postLevel} (internal only)` : 'Pick the post; the level follows it.'}>
            <Select value={form.designation}
              onChange={(e) => {
                const post = posts.find((item) => item.name === e.target.value);
                set({ designation: e.target.value, level: post ? post.level : form.level });
              }}>
              <option value="">Select a post…</option>
              {posts.map((post) => (
                <option key={post.id} value={post.name}>{post.name}</option>
              ))}
              {form.designation && !posts.some((post) => post.name === form.designation) && (
                <option value={form.designation}>{form.designation} (custom)</option>
              )}
            </Select>
          </Field>
          <Field label="Officer level" required hint="L1 handles complaints; L2–L4 receive escalations.">
            <Select value={form.level} onChange={(e) => set({ level: Number(e.target.value) })}>
              {LEVELS.map((level) => <option key={level} value={level}>L{level}</option>)}
            </Select>
          </Field>
          <Field label="Employee code">
            <Input value={form.employee_code} onChange={(e) => set({ employee_code: e.target.value })}
              placeholder="e.g. PWD-1042" />
          </Field>
          <Field label="Official mobile">
            <Input value={form.mobile} onChange={(e) => set({ mobile: e.target.value })}
              placeholder="10-digit number" />
          </Field>
          <Field label="Official email">
            <Input type="email" value={form.email} onChange={(e) => set({ email: e.target.value })}
              placeholder="name@dhamtari.gov.in" />
          </Field>
          <Field label="Reports to (escalation target)">
            <Select value={form.reports_to_id}
              onChange={(e) => set({ reports_to_id: e.target.value })}>
              <option value="">Not set</option>
              {sameDepartment.map((officer) => (
                <option key={officer.id} value={officer.id}>
                  {officer.full_name} (L{officer.level})
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Jurisdiction type">
            <Select value={form.jurisdiction_type}
              onChange={(e) => set({ jurisdiction_type: e.target.value })}>
              {SCOPES.map((scope) => <option key={scope} value={scope}>{scope}</option>)}
              {form.jurisdiction_type === 'radius' && <option value="radius">GPS radius</option>}
            </Select>
          </Field>
          {initial?.location && (
            <Field label="Coverage radius (km)"
              hint="Complaints within this distance of the officer's shared GPS location reach them.">
              <Input type="number" min="0.5" max="50" step="0.5" value={form.radius_km}
                onChange={(e) => set({ radius_km: e.target.value })} />
            </Field>
          )}
          <Field label="Jurisdiction value" hint="Ward / block / village name, or 'District' for L3–L4.">
            <Input value={form.jurisdiction_value}
              onChange={(e) => set({ jurisdiction_value: e.target.value })}
              placeholder="e.g. Ward 5" />
          </Field>
        </div>
        <div className="flex flex-wrap gap-4 pt-1">
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={form.available}
              onChange={(e) => set({ available: e.target.checked })}
              className="h-4 w-4 rounded border-slate-300 text-blue-700" />
            Available for new complaints
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={form.active}
              onChange={(e) => set({ active: e.target.checked })}
              className="h-4 w-4 rounded border-slate-300 text-blue-700" />
            Account active
          </label>
        </div>
        <p className="text-[11px] text-slate-500">
          TAT hours are configured per department (Departments → TAT) so they stay consistent for
          every officer in that department.
        </p>
      </div>
    </Modal>
  );
}

function telegramStatus(officer) {
  if (officer.telegram_connected) return 'connected';
  if (officer.telegram_linked_at) return 'revoked';
  return 'none';
}

// "📍 Kurud · 4 km" for GPS officers, otherwise the jurisdiction name/type.
function jurisdictionText(officer) {
  if (officer.location) {
    return `📍 ${officer.jurisdiction_value || 'GPS location'} · ${officer.location.radius_km} km`;
  }
  return officer.jurisdiction_value || officer.jurisdiction_type;
}

// Date -> value for <input type="datetime-local"> in the browser's own timezone.
function toLocalInput(date) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
    + `T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function InviteLinkModal({ open, departments, onClose }) {
  const toast = useToast();
  const links = useFetch(() => LinkApi.list(), [open]);
  const [form, setForm] = useState({ department_id: '', label: '', ttl_hours: 72, max_uses: 10 });
  const [created, setCreated] = useState(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(null);
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState(null);   // row asking "are you sure?"
  const [removing, setRemoving] = useState(false);

  const removeLink = async (id) => {
    setRemoving(true);
    try {
      await LinkApi.remove(id);
      setDeletingId(null);
      if (editing?.id === id) setEditing(null);
      if (created?.id === id) setCreated(null);
      links.reload();
      toast.push('Link deleted', 'success');
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    } finally {
      setRemoving(false);
    }
  };

  const startEdit = (link) => {
    setEditing({
      id: link.id,
      label: link.label || '',
      department_id: link.department_id || '',
      max_uses: link.max_uses,
      uses: link.uses,
      expires: toLocalInput(new Date(link.expires_at)),
    });
  };

  const extendBy = (days) => {
    setEditing((current) => ({
      ...current,
      expires: toLocalInput(new Date(Date.now() + days * 24 * 60 * 60 * 1000)),
    }));
  };

  const saveEdit = async () => {
    const when = new Date(editing.expires);
    if (!editing.expires || Number.isNaN(when.getTime())) {
      toast.push('Pick a valid expiry date and time', 'error');
      return;
    }
    setSaving(true);
    try {
      await LinkApi.update(editing.id, {
        label: editing.label,
        department_id: editing.department_id || null,
        max_uses: Number(editing.max_uses),
        expires_at: when.toISOString(),
      });
      setEditing(null);
      setCreated(null);
      links.reload();
      toast.push('Link updated', 'success');
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    } finally {
      setSaving(false);
    }
  };

  const create = async () => {
    setBusy(true);
    try {
      const data = await LinkApi.create({
        department_id: form.department_id || null,
        label: form.label,
        ttl_hours: Number(form.ttl_hours),
        max_uses: Number(form.max_uses),
      });
      setCreated(data);
      links.reload();
      toast.push('Invitation link created', 'success');
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id) => {
    try {
      await LinkApi.revoke(id);
      links.reload();
      toast.push('Link revoked', 'success');
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    }
  };

  const copy = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.push('Copied', 'success');
    } catch {
      toast.push('Could not copy', 'error');
    }
  };

  return (
    <Modal open={open} onClose={onClose} width="max-w-2xl"
      title="Officer invitation links"
      subtitle="Officers can only register through a link; a bare /start creates nothing."
      footer={<Button variant="secondary" onClick={onClose}>Close</Button>}>
      <div className="space-y-4">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field label="Department" hint="Leave empty for a district-wide link.">
            <Select value={form.department_id}
              onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
              <option value="">Any department</option>
              {departments.map((dept) => (
                <option key={dept.id} value={dept.id}>{dept.name}</option>
              ))}
            </Select>
          </Field>
          <Field label="Label" hint="e.g. PWD onboarding, November">
            <Input value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} />
          </Field>
          <Field label="How many officers can use it">
            <Input type="number" min="1" max="500" value={form.max_uses}
              onChange={(e) => setForm({ ...form, max_uses: e.target.value })} />
          </Field>
          <Field label="Valid for">
            <Select value={form.ttl_hours}
              onChange={(e) => setForm({ ...form, ttl_hours: e.target.value })}>
              <option value={24}>24 hours</option>
              <option value={72}>3 days</option>
              <option value={168}>7 days</option>
              <option value={720}>30 days</option>
            </Select>
          </Field>
        </div>

        <Button loading={busy} onClick={create}><Link2 size={13} /> Create link</Button>

        {created && (
          <div className="rounded-lg border border-blue-200 bg-blue-50 p-3">
            {created.url ? (
              <>
                <p className="text-[11px] text-slate-600">Send this link to the officer</p>
                <p className="mt-1 break-all font-mono text-[12px] text-slate-900">{created.url}</p>
                <Button size="sm" variant="secondary" className="mt-2"
                  onClick={() => copy(created.url)}>
                  <Copy size={12} /> Copy link
                </Button>
              </>
            ) : (
              <p className="text-[11px] text-slate-700">
                Set <code>TELEGRAM_BOT_USERNAME</code> to get a clickable t.me link. Token:{' '}
                <code className="font-mono">{created.token}</code>
              </p>
            )}
            <p className="mt-2 text-[11px] text-slate-500">
              {created.department} · {created.remaining} of {created.max_uses} uses left · expires{' '}
              {new Date(created.expires_at).toLocaleString('en-IN')}
            </p>
          </div>
        )}

        {editing && (
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 space-y-3">
            <p className="text-xs font-semibold text-slate-800">
              Edit link · the URL stays the same
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field label="Label">
                <Input value={editing.label}
                  onChange={(e) => setEditing({ ...editing, label: e.target.value })} />
              </Field>
              <Field label="Department">
                <Select value={editing.department_id}
                  onChange={(e) => setEditing({ ...editing, department_id: e.target.value })}>
                  <option value="">Any department</option>
                  {departments.map((dept) => (
                    <option key={dept.id} value={dept.id}>{dept.name}</option>
                  ))}
                </Select>
              </Field>
              <Field label="How many officers can use it"
                hint={`Already used ${editing.uses} time(s).`}>
                <Input type="number" min={Math.max(1, editing.uses)} max="500"
                  value={editing.max_uses}
                  onChange={(e) => setEditing({ ...editing, max_uses: e.target.value })} />
              </Field>
              <Field label="Expires on" hint="Your local time. At most 90 days ahead.">
                <Input type="datetime-local" value={editing.expires}
                  min={toLocalInput(new Date())}
                  onChange={(e) => setEditing({ ...editing, expires: e.target.value })} />
              </Field>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-slate-600">Set expiry to:</span>
              {[[1, '1 day'], [3, '3 days'], [7, '7 days'], [30, '30 days']].map(([days, text]) => (
                <Button key={days} size="sm" variant="secondary" onClick={() => extendBy(days)}>
                  {text} from now
                </Button>
              ))}
            </div>
            <div className="flex gap-2">
              <Button loading={saving} onClick={saveEdit}>Save changes</Button>
              <Button variant="secondary" onClick={() => setEditing(null)}>Cancel</Button>
            </div>
          </div>
        )}

        <div>
          <p className="mb-2 text-xs font-semibold text-slate-700">Links</p>
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
            {(links.data?.items || []).length === 0 && (
              <li className="px-3 py-4 text-center text-[11px] text-slate-500">No links yet</li>
            )}
            {(links.data?.items || []).map((link) => (
              <li key={link.id}
                className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                <div className="min-w-0">
                  <p className="truncate text-[12px] font-medium text-slate-800">
                    {link.label || link.department}
                  </p>
                  <p className="text-[10px] text-slate-500">
                    {link.department} · {link.remaining}/{link.max_uses} left
                    {link.revoked ? ' · revoked' : link.expired ? ' · expired' : ''}
                    {!link.revoked && ` · ${link.expired ? 'expired' : 'expires'} `
                      + new Date(link.expires_at).toLocaleString('en-IN')}
                  </p>
                </div>
                <div className="flex items-center gap-1.5">
                  <button title="Copy link" onClick={() => copy(link.url || link.token)}
                    className="rounded p-1.5 text-slate-500 hover:bg-slate-100">
                    <Copy size={13} />
                  </button>
                  {!link.revoked && (
                    <button title="Edit link / change expiry" onClick={() => startEdit(link)}
                      className="rounded p-1.5 text-slate-600 hover:bg-slate-100">
                      <Pencil size={13} />
                    </button>
                  )}
                  {!link.revoked && (
                    <button title="Revoke link" onClick={() => revoke(link.id)}
                      className="rounded p-1.5 text-red-600 hover:bg-red-50">
                      <ShieldOff size={13} />
                    </button>
                  )}
                  <button title="Delete link" onClick={() => setDeletingId(link.id)}
                    className="rounded p-1.5 text-red-600 hover:bg-red-50">
                    <Trash2 size={13} />
                  </button>
                </div>
                {deletingId === link.id && (
                  <div className="flex w-full flex-wrap items-center justify-between gap-2 rounded-md bg-red-50 px-2 py-1.5">
                    <p className="text-[11px] text-red-700">
                      Delete this link? It will stop working immediately.
                      Officers already registered through it are not affected.
                    </p>
                    <div className="flex gap-1.5">
                      <Button size="sm" variant="danger" loading={removing}
                        onClick={() => removeLink(link.id)}>Delete</Button>
                      <Button size="sm" variant="secondary" disabled={removing}
                        onClick={() => setDeletingId(null)}>Cancel</Button>
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Modal>
  );
}


export default function Officers({ onNavigate }) {
  const toast = useToast();
  const [tab, setTab] = useState('table');
  const [search, setSearch] = useState('');
  const [departmentId, setDepartmentId] = useState('');
  const [level, setLevel] = useState('');
  const [status, setStatus] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState('');
  const [inviteFor, setInviteFor] = useState(null);
  const [linksOpen, setLinksOpen] = useState(false);
  const [invitation, setInvitation] = useState(null);
  const [inviteTtl, setInviteTtl] = useState(48);
  const [pendingInvites, setPendingInvites] = useState([]);
  const [confirm, setConfirm] = useState(null);

  const officers = useFetch(() => OfficerApi.list({}), []);
  const departments = useFetch(() => DepartmentApi.list(), []);

  const rows = useMemo(() => {
    let list = officers.data || [];
    if (search.trim()) {
      const needle = search.trim().toLowerCase();
      list = list.filter((officer) =>
        officer.full_name.toLowerCase().includes(needle)
        || (officer.employee_code || '').toLowerCase().includes(needle)
        || (officer.designation || '').toLowerCase().includes(needle));
    }
    if (departmentId) list = list.filter((officer) => officer.department_id === departmentId);
    if (level) list = list.filter((officer) => officer.level === Number(level));
    if (status === 'active') list = list.filter((officer) => officer.active);
    if (status === 'inactive') list = list.filter((officer) => !officer.active);
    if (status === 'connected') list = list.filter((officer) => officer.telegram_connected);
    if (status === 'not_connected') list = list.filter((officer) => !officer.telegram_connected);
    return list;
  }, [officers.data, search, departmentId, level, status]);

  const saveOfficer = async (payload) => {
    setBusy('form');
    try {
      if (editing) {
        await OfficerApi.update(editing.id, payload);
        toast.push('Officer updated', 'success');
        setFormOpen(false);
        setEditing(null);
      } else {
        const created = await OfficerApi.create(payload);
        toast.push('Officer created - generate a Telegram invitation next', 'success');
        setFormOpen(false);
        setInviteFor(created);
        setInvitation(null);
      }
      officers.reload();
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    } finally {
      setBusy('');
    }
  };

  const createInvitation = async () => {
    if (!inviteFor) return;
    setBusy('invite');
    try {
      const data = await OfficerApi.invite(inviteFor.id, Number(inviteTtl));
      setInvitation(data);
      setPendingInvites((current) => [...new Set([...current, inviteFor.id])]);
      toast.push('Invitation code generated', 'success');
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    } finally {
      setBusy('');
    }
  };

  const copyCode = async (code) => {
    try {
      await navigator.clipboard.writeText(code);
      toast.push('Code copied to clipboard', 'success');
    } catch {
      toast.push('Copy failed - select the code manually', 'error');
    }
  };

  const act = async (label, action, message) => {
    setBusy(label);
    try {
      await action();
      toast.push(message, 'success');
      officers.reload();
    } catch (err) {
      toast.push(apiErrorMessage(err), 'error');
    } finally {
      setBusy('');
      setConfirm(null);
    }
  };

  if (officers.loading || departments.loading) return <LoadingBlock label="Loading officers…" />;
  if (officers.error) return <ErrorState message={officers.error} onRetry={officers.reload} />;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Officers" subtitle={`${rows.length} shown`}
          actions={(
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" onClick={officers.reload}>
                <RefreshCcw size={13} />
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setLinksOpen(true)}>
                <Link2 size={13} /> Invite link
              </Button>
              <Button size="sm" onClick={() => { setEditing(null); setFormOpen(true); }}>
                <Plus size={13} /> Add officer
              </Button>
            </div>
          )} />
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3 p-4">
          <SearchInput value={search} onChange={setSearch} placeholder="Name, code or designation…" />
          <Select value={departmentId} onChange={(e) => setDepartmentId(e.target.value)}>
            <option value="">All departments</option>
            {(departments.data || []).map((dept) => (
              <option key={dept.id} value={dept.id}>{dept.name}</option>
            ))}
          </Select>
          <div className="flex gap-2">
            <Select value={level} onChange={(e) => setLevel(e.target.value)}>
              <option value="">Any level</option>
              {LEVELS.map((value) => <option key={value} value={value}>L{value}</option>)}
            </Select>
            <Select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">Any status</option>
              <option value="active">Active</option>
              <option value="inactive">Inactive</option>
              <option value="connected">Telegram connected</option>
              <option value="not_connected">Telegram missing</option>
            </Select>
          </div>
        </div>
        <div className="px-4 pb-3 flex gap-2">
          <Button size="sm" variant={tab === 'table' ? 'navy' : 'secondary'}
            onClick={() => setTab('table')}>Officer list</Button>
          <Button size="sm" variant={tab === 'hierarchy' ? 'navy' : 'secondary'}
            onClick={() => setTab('hierarchy')}>L1–L4 hierarchy</Button>
        </div>
      </Card>

      {tab === 'table' ? (
        <Card>
          <DataTable
            rows={rows}
            pageSize={12}
            dense
            emptyTitle="No officers match"
            emptyMessage="Add an officer to start routing complaints."

            columns={[
              { key: 'employee_code', label: 'Officer ID',
                render: (row) => <span className="text-[11px] font-semibold text-slate-600">
                  {row.employee_code || row.id.slice(0, 8)}
                </span> },
              { key: 'full_name', label: 'Name', sortable: true,
                render: (row) => (
                  <div>
                    <p className="text-xs font-semibold text-slate-800">{row.full_name}</p>
                    <p className="text-[10px] text-slate-400">{row.designation || 'Officer'}</p>
                  </div>
                ) },
              { key: 'department', label: 'Department' },
              { key: 'level', label: 'Level', sortable: true,
                render: (row) => <LevelBadge level={row.level} /> },
              { key: 'jurisdiction', label: 'Jurisdiction',
                render: (row) => (
                  <span className="text-[11px] text-slate-600">
                    {jurisdictionText(row)}
                  </span>
                ) },
              { key: 'telegram', label: 'Telegram',
                render: (row) => (
                  <TelegramBadge status={pendingInvites.includes(row.id) && !row.telegram_connected
                    ? 'pending' : telegramStatus(row)} />
                ) },
              { key: 'open_complaints', label: 'Pending', align: 'right', sortable: true },
              { key: 'active', label: 'Status',
                render: (row) => (
                  row.registration_status === 'pending' ? (
                    <span className="text-[11px] font-semibold text-amber-700">
                      Pending approval
                    </span>
                  ) : (
                    <span className={row.active ? 'text-[11px] font-semibold text-emerald-700'
                      : 'text-[11px] font-semibold text-red-600'}>
                      {row.active ? 'Active' : 'Inactive'}
                    </span>
                  )
                ) },
              { key: 'actions', label: 'Actions', align: 'right',
                render: (row) => (
                  <div className="flex justify-end gap-1.5">
                    {row.registration_status === 'pending' && (
                      <>
                        <button title="Approve registration"
                          onClick={() => act('approve', () => OfficerApi.approve(row.id),
                            'Officer approved')}
                          className="p-1.5 rounded text-emerald-600 hover:bg-emerald-50">
                          <UserCheck size={13} />
                        </button>
                        <button title="Reject registration"
                          onClick={() => setConfirm({
                            title: 'Reject this registration?',
                            message: `${row.full_name} stays inactive and gets no assignments.`,
                            label: 'Reject', tone: 'danger',
                            action: () => act('reject', () => OfficerApi.reject(row.id),
                              'Registration rejected'),
                          })}
                          className="p-1.5 rounded text-red-600 hover:bg-red-50">
                          <UserX size={13} />
                        </button>
                      </>
                    )}
                    <button title="Edit" onClick={() => { setEditing(row); setFormOpen(true); }}
                      className="p-1.5 rounded text-slate-500 hover:bg-slate-100">
                      <Pencil size={13} />
                    </button>
                    <button title="Generate Telegram invitation"
                      onClick={() => { setInviteFor(row); setInvitation(null); }}
                      className="p-1.5 rounded text-blue-700 hover:bg-blue-50">
                      <KeyRound size={13} />
                    </button>
                    {row.telegram_connected && (
                      <button title="Revoke Telegram access"
                        onClick={() => setConfirm({
                          title: 'Revoke Telegram access?',
                          message: `${row.full_name} will stop receiving assignments until a new invitation is redeemed.`,
                          label: 'Revoke', tone: 'danger',
                          action: () => act('revoke', () => OfficerApi.revokeTelegram(row.id),
                            'Telegram access revoked'),
                        })}
                        className="p-1.5 rounded text-amber-600 hover:bg-amber-50">
                        <ShieldOff size={13} />
                      </button>
                    )}
                    <button title={row.active ? 'Deactivate' : 'Activate'}
                      onClick={() => setConfirm({
                        title: row.active ? 'Deactivate officer?' : 'Activate officer?',
                        message: row.active
                          ? `${row.full_name} will no longer receive new complaints.`
                          : `${row.full_name} will be available for routing again.`,
                        label: row.active ? 'Deactivate' : 'Activate',
                        tone: row.active ? 'danger' : 'primary',
                        action: () => act('toggle',
                          () => OfficerApi.update(row.id, { active: !row.active }),
                          row.active ? 'Officer deactivated' : 'Officer activated'),
                      })}
                      className={row.active ? 'p-1.5 rounded text-red-600 hover:bg-red-50'
                        : 'p-1.5 rounded text-emerald-600 hover:bg-emerald-50'}>
                      {row.active ? <UserX size={13} /> : <UserCheck size={13} />}
                    </button>
                    <button title="Delete officer"
                      onClick={() => setConfirm({
                        title: 'Delete this officer?',
                        message: `${row.full_name}${row.designation ? ` (${row.designation})` : ''} `
                          + 'will be removed permanently and disconnected from Telegram. '
                          + 'Their open tickets move to another officer of the same department, '
                          + 'or to review if there is none. Closed tickets keep their history.',
                        label: 'Delete', tone: 'danger',
                        action: () => act('delete', async () => {
                          const result = await OfficerApi.remove(row.id);
                          if (result?.reassigned || result?.needs_review) {
                            toast.push(`${result.reassigned} ticket(s) reassigned, `
                              + `${result.needs_review} sent to review`, 'success');
                          }
                        }, 'Officer deleted'),
                      })}
                      className="p-1.5 rounded text-red-600 hover:bg-red-50">
                      <Trash2 size={13} />
                    </button>
                  </div>
                ) },
            ]}
          />
        </Card>
      ) : (
        <div className="space-y-4">
          {(departments.data || []).map((dept) => {
            const deptOfficers = (officers.data || []).filter((officer) =>
              officer.department_id === dept.id);
            if (deptOfficers.length === 0) return null;
            return (
              <Card key={dept.id}>
                <CardHeader title={dept.name} subtitle={`${deptOfficers.length} officers`} />
                <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 p-4">
                  {LEVELS.map((levelValue) => {
                    const levelOfficers = deptOfficers.filter((officer) =>
                      officer.level === levelValue);
                    return (
                      <div key={levelValue}
                        className="rounded-lg border border-slate-200 bg-slate-50/60 p-2">
                        <p className="mb-2 flex items-center gap-1.5 text-[11px] text-slate-500">
                          <LevelBadge level={levelValue} /> Level {levelValue}
                        </p>
                        <div className="space-y-1.5">
                          {levelOfficers.map((officer) => (
                            <div key={officer.id}
                              className="rounded-md bg-white border border-slate-200 px-2 py-1.5">
                              <p className="text-xs font-semibold text-slate-800">
                                {officer.full_name}
                              </p>
                              <p className="text-[10px] text-slate-500">
                                {jurisdictionText(officer)}
                                {' · '}{officer.open_complaints} pending
                              </p>
                              <div className="mt-1">
                                <TelegramBadge status={pendingInvites.includes(officer.id)
                                  && !officer.telegram_connected ? 'pending'
                                  : telegramStatus(officer)} />
                              </div>
                            </div>
                          ))}
                          {levelOfficers.length === 0 && (
                            <p className="text-[10px] text-slate-400">No officer configured</p>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <OfficerForm open={formOpen} initial={editing} departments={departments.data || []}
        peers={officers.data || []} busy={busy === 'form'}
        onClose={() => { setFormOpen(false); setEditing(null); }}
        onSave={saveOfficer} />

      <Modal open={Boolean(inviteFor)} onClose={() => { setInviteFor(null); setInvitation(null); }}
        title={`Telegram onboarding · ${inviteFor?.full_name || ''}`}
        subtitle="One-time code the officer sends to the bot."

        footer={(
          <>
            <Button variant="secondary" onClick={() => { setInviteFor(null); setInvitation(null); }}>
              Close
            </Button>
            <Button loading={busy === 'invite'} onClick={createInvitation}>
              {invitation ? 'Generate a new code' : 'Generate invitation code'}
            </Button>
          </>
        )}>
        <div className="space-y-3">
          <Field label="Code validity">
            <Select value={inviteTtl} onChange={(e) => setInviteTtl(e.target.value)}>
              <option value={24}>24 hours</option>
              <option value={48}>48 hours</option>
              <option value={168}>7 days</option>
            </Select>
          </Field>

          {invitation && (
            <div className="rounded-lg border border-blue-200 bg-blue-50 p-4 text-center">
              <p className="text-[11px] text-slate-600">Invitation code</p>
              <p className="mt-1 font-mono text-[18px] font-semibold text-slate-900">
                {invitation.code}
              </p>

              <p className="mt-1 text-[11px] text-blue-700">
                Expires {new Date(invitation.expires_at).toLocaleString('en-IN')}
              </p>
              <Button size="sm" variant="secondary" className="mt-2"
                onClick={() => copyCode(invitation.code)}>
                <Copy size={12} /> Copy code
              </Button>
            </div>
          )}

          <div className="rounded-lg border border-slate-200 p-3">
            <p className="text-xs font-semibold text-slate-700">Officer steps</p>
            <ol className="mt-1 list-decimal space-y-0.5 pl-4 text-[11px] text-slate-600">
              <li>Open the grievance bot in Telegram and press Start.</li>
              <li>Send <code className="rounded-sm bg-slate-100 px-1">/officer {invitation?.code || 'GRV-XXXXXXXX'}</code>
                {' '}or paste the code.</li>
              <li>The account links immediately. Assignments arrive with action buttons.</li>
            </ol>
            <p className="mt-2 text-[11px] text-slate-500">
              Single use. One Telegram account per officer.
            </p>

          </div>

          {!invitation && (
            <InlineAlert tone="info">
              Generating a code revokes any unused codes for this officer.
            </InlineAlert>
          )}

        </div>
      </Modal>

      <InviteLinkModal open={linksOpen} departments={departments.data || []}
        onClose={() => setLinksOpen(false)} />

      <ConfirmDialog open={Boolean(confirm)} title={confirm?.title} message={confirm?.message}
        confirmLabel={confirm?.label} tone={confirm?.tone} loading={Boolean(busy)}
        onCancel={() => setConfirm(null)} onConfirm={() => confirm?.action()} />
    </div>
  );
}





