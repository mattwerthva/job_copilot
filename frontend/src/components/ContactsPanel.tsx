// Contacts panel — primary + others, add/edit/remove (PRD §7B).
//
// A contact is a shared person, not a field of this opportunity: Edit changes
// them on every opportunity they are linked to, so the edit form says how many
// when it is more than this one. Remove takes them off this opportunity only.
//
// OWNER: WP2.2 — do not edit from other screens.

import { useState } from "react";
import type { ContactCreate, ContactUpdate, LinkedContact } from "../lib/api";
import ConfirmButton from "./ConfirmButton";

interface ContactsPanelProps {
  contacts: LinkedContact[];
  primaryContactId: number | null;
  onAddContact: (body: ContactCreate) => void;
  onUpdateContact: (id: number, body: ContactUpdate) => void;
  /** Set this contact as the opportunity's primary POC (opportunity-scoped). */
  onMakePrimary: (contactId: number) => void;
  /** Unlink from this opportunity; the person is kept. */
  onRemoveContact: (contactId: number) => void;
  /** The contact a removal is in flight for. */
  removingId: number | null;
}

const EMPTY_DRAFT = { name: "", title: "", email: "", phone: "", company: "" };

export default function ContactsPanel({
  contacts,
  primaryContactId,
  onAddContact,
  onUpdateContact,
  onMakePrimary,
  onRemoveContact,
  removingId,
}: ContactsPanelProps) {
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState(EMPTY_DRAFT);

  const sorted = [...contacts].sort((a, b) => {
    if (a.id === primaryContactId) return -1;
    if (b.id === primaryContactId) return 1;
    return a.name.localeCompare(b.name);
  });

  function submitAdd() {
    if (!draft.name.trim()) return;
    onAddContact({
      name: draft.name.trim(),
      title: draft.title.trim() || null,
      email: draft.email.trim() || null,
      phone: draft.phone.trim() || null,
      company: draft.company.trim() || null,
      is_primary: contacts.length === 0,
    });
    setDraft(EMPTY_DRAFT);
    setAdding(false);
  }

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-slate-700">Contacts</h2>
        <button
          type="button"
          onClick={() => setAdding((a) => !a)}
          className="rounded bg-slate-900 px-2 py-1 text-xs text-white"
        >
          {adding ? "Cancel" : "+ Contact"}
        </button>
      </div>

      {adding && (
        <div className="mb-4 grid grid-cols-2 gap-2 rounded border border-slate-200 p-3">
          <input
            className="col-span-2 rounded border border-slate-300 px-2 py-1 text-sm"
            placeholder="Name *"
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
          <input
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            placeholder="Title"
            value={draft.title}
            onChange={(e) => setDraft({ ...draft, title: e.target.value })}
          />
          <input
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            placeholder="Company"
            value={draft.company}
            onChange={(e) => setDraft({ ...draft, company: e.target.value })}
          />
          <input
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            placeholder="Email"
            value={draft.email}
            onChange={(e) => setDraft({ ...draft, email: e.target.value })}
          />
          <input
            className="rounded border border-slate-300 px-2 py-1 text-sm"
            placeholder="Phone"
            value={draft.phone}
            onChange={(e) => setDraft({ ...draft, phone: e.target.value })}
          />
          <button
            type="button"
            onClick={submitAdd}
            className="col-span-2 rounded bg-slate-900 px-2 py-1 text-xs text-white"
          >
            Save contact
          </button>
        </div>
      )}

      <div className="flex flex-col gap-3">
        {sorted.length === 0 && <p className="text-sm text-slate-400">No contacts yet.</p>}
        {sorted.map((c) => (
          <ContactRow
            key={c.id}
            contact={c}
            isPrimary={c.id === primaryContactId}
            onUpdate={(body) => onUpdateContact(c.id, body)}
            onMakePrimary={() => onMakePrimary(c.id)}
            onRemove={() => onRemoveContact(c.id)}
            removing={removingId === c.id}
          />
        ))}
      </div>
    </div>
  );
}

function ContactRow({
  contact,
  isPrimary,
  onUpdate,
  onMakePrimary,
  onRemove,
  removing,
}: {
  contact: LinkedContact;
  isPrimary: boolean;
  onUpdate: (body: ContactUpdate) => void;
  onMakePrimary: () => void;
  onRemove: () => void;
  removing: boolean;
}) {
  const others = contact.opportunity_count - 1;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({
    name: contact.name,
    title: contact.title ?? "",
    email: contact.email ?? "",
    phone: contact.phone ?? "",
    company: contact.company ?? "",
    notes: contact.notes ?? "",
  });

  function startEdit() {
    setDraft({
      name: contact.name,
      title: contact.title ?? "",
      email: contact.email ?? "",
      phone: contact.phone ?? "",
      company: contact.company ?? "",
      notes: contact.notes ?? "",
    });
    setEditing(true);
  }

  function save() {
    const body: ContactUpdate = {};
    if (draft.name !== contact.name) body.name = draft.name;
    if (draft.title !== (contact.title ?? "")) body.title = draft.title || null;
    if (draft.email !== (contact.email ?? "")) body.email = draft.email || null;
    if (draft.phone !== (contact.phone ?? "")) body.phone = draft.phone || null;
    if (draft.company !== (contact.company ?? "")) body.company = draft.company || null;
    if (draft.notes !== (contact.notes ?? "")) body.notes = draft.notes || null;
    if (Object.keys(body).length > 0) onUpdate(body);
    setEditing(false);
  }

  if (!editing) {
    return (
      <div className="rounded border border-slate-200 p-2">
        <div className="flex items-center justify-between">
          <div>
            <span className="font-medium">{contact.name}</span>
            {isPrimary && (
              <span className="ml-2 rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-800">
                Primary
              </span>
            )}
          </div>
          <div className="flex gap-2">
            {!isPrimary && (
              <button
                type="button"
                onClick={onMakePrimary}
                className="text-xs text-slate-500 hover:underline"
              >
                Make primary
              </button>
            )}
            <button type="button" onClick={startEdit} className="text-xs text-slate-500 hover:underline">
              Edit
            </button>
            <ConfirmButton
              label="Remove"
              confirmLabel={isPrimary ? "Remove — leaves no primary" : "Remove from this opportunity"}
              title={
                others > 0
                  ? `Takes ${contact.name} off this opportunity; they stay on ${others} other(s)`
                  : `Takes ${contact.name} off this opportunity; they stay in the address book`
              }
              pending={removing}
              onConfirm={onRemove}
            />
          </div>
        </div>
        <p className="text-xs text-slate-500">
          {[contact.title, contact.company].filter(Boolean).join(" · ") || "—"}
        </p>
        <p className="text-xs text-slate-500">
          {[contact.email, contact.phone].filter(Boolean).join(" · ") || "—"}
        </p>
        {contact.notes && <p className="mt-1 text-xs text-slate-600">{contact.notes}</p>}
      </div>
    );
  }

  return (
    <div className="rounded border border-slate-300 p-2">
      {others > 0 && (
        <p className="mb-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-800">
          Shared with {others} other {others === 1 ? "opportunity" : "opportunities"}. Changes here
          change all {contact.opportunity_count}. If this is the wrong person for this role, Remove
          them and add the right one instead.
        </p>
      )}
      <div className="grid grid-cols-2 gap-2">
        <input
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={draft.name}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          placeholder="Name"
        />
        <input
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={draft.title}
          onChange={(e) => setDraft({ ...draft, title: e.target.value })}
          placeholder="Title"
        />
        <input
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={draft.company}
          onChange={(e) => setDraft({ ...draft, company: e.target.value })}
          placeholder="Company"
        />
        <input
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={draft.email}
          onChange={(e) => setDraft({ ...draft, email: e.target.value })}
          placeholder="Email"
        />
        <input
          className="rounded border border-slate-300 px-2 py-1 text-sm"
          value={draft.phone}
          onChange={(e) => setDraft({ ...draft, phone: e.target.value })}
          placeholder="Phone"
        />
        <input
          className="col-span-2 rounded border border-slate-300 px-2 py-1 text-sm"
          value={draft.notes}
          onChange={(e) => setDraft({ ...draft, notes: e.target.value })}
          placeholder="Notes"
        />
      </div>
      <div className="mt-2 flex gap-2">
        <button type="button" onClick={save} className="rounded bg-slate-900 px-2 py-1 text-xs text-white">
          Save
        </button>
        <button
          type="button"
          onClick={() => setEditing(false)}
          className="rounded px-2 py-1 text-xs text-slate-600"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
