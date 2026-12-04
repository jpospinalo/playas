"use client";

import { useAuth } from "@/components/providers/AuthProvider";
import { getTokenForUser } from "@/lib/auth";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  type AdminConversationMessageRow,
  type AdminConversationRow,
  listAdminConversationMessages,
  listAdminUserConversations,
} from "@/lib/api";
import { useDialog } from "@/components/common/useDialog";
import { restErrorMessage } from "@/lib/httpTimeout";

const PAGE_SIZE = 20;

function formatDateTime(iso: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("es-CO", { dateStyle: "medium", timeStyle: "short" }).format(d);
}

const ROLE_LABELS: Record<string, string> = {
  user: "Usuario",
  assistant: "Asistente",
};

export default function UserConversationsPage() {
  const { user } = useAuth();
  const userId = user?.user_id ?? "";
  const params = useParams<{ uid: string }>();
  const uid = params.uid;
  const email = useSearchParams().get("email");

  const [conversations, setConversations] = useState<AdminConversationRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [messagesTarget, setMessagesTarget] = useState<AdminConversationRow | null>(null);

  const refresh = useCallback(async () => {
    try {
      const data = await listAdminUserConversations(
        uid,
        { page, pageSize: PAGE_SIZE },
        getTokenForUser(userId),
      );
      setConversations(data.items);
      setTotal(data.total);
      setError(null);
    } catch (e) {
      setError(restErrorMessage(e, "Error desconocido"));
    } finally {
      setLoading(false);
    }
  }, [userId, uid, page]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refresh();
  }, [refresh]);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <Link
          href="/admin/usuarios"
          className="inline-flex items-center gap-1 text-xs text-muted transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            width="11"
            height="11"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="m15 18-6-6 6-6" />
          </svg>
          Volver a usuarios
        </Link>
        <h1
          className="mt-2 text-3xl font-medium tracking-tight text-foreground"
          style={{ letterSpacing: "-0.02em" }}
        >
          Conversaciones{email ? <> de <span className="font-mono">{email}</span></> : null}
        </h1>
        <p className="mt-1.5 text-sm text-muted">
          {loading
            ? "Cargando…"
            : `${total} conversación${total !== 1 ? "es" : ""}, con o sin calificación — solo lectura.`}
        </p>
      </div>

      {error ? (
        <div role="alert" className="rounded-2xl border border-border bg-elevated/40 p-6 text-sm text-muted">
          Error: {error}
        </div>
      ) : loading ? (
        <div className="flex items-center justify-center py-16">
          <span className="text-sm text-muted">Cargando conversaciones…</span>
        </div>
      ) : conversations.length === 0 ? (
        <div className="rounded-2xl border border-border bg-elevated/40 p-8 text-center text-sm text-muted">
          Este usuario no tiene conversaciones.
        </div>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-border bg-elevated/40 backdrop-blur-sm">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-border text-sm">
              <caption className="sr-only">Conversaciones del usuario</caption>
              <thead>
                <tr className="bg-surface/50">
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Título</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Mensajes</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Creada</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Actualizada</th>
                  <th scope="col" className="px-4 py-3 text-right text-[11px] font-medium text-subtle">Acciones</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {conversations.map((c) => (
                  <tr key={c.id} className="transition-colors hover:bg-surface/40">
                    <td className="px-4 py-3 text-xs text-foreground">
                      {c.title ?? <span className="italic text-subtle">Sin título</span>}
                    </td>
                    <td className="px-4 py-3 text-xs text-muted tabular-nums">{c.messageCount}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-muted tabular-nums">
                      {formatDateTime(c.createdAt)}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-muted tabular-nums">
                      {formatDateTime(c.updatedAt)}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => setMessagesTarget(c)}
                        className="rounded-full border border-border px-3 py-1 text-xs text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                      >
                        Ver mensajes
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {!loading && !error && total > PAGE_SIZE ? (
        <div className="flex items-center justify-between text-xs text-muted">
          <span>
            Página {page} de {totalPages}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1}
              className="rounded-full border border-border px-3 py-1.5 text-xs text-muted transition-colors hover:bg-elevated hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              Anterior
            </button>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages}
              className="rounded-full border border-border px-3 py-1.5 text-xs text-muted transition-colors hover:bg-elevated hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              Siguiente
            </button>
          </div>
        </div>
      ) : null}

      {messagesTarget ? (
        <ConversationMessagesModal
          uid={uid}
          userId={userId}
          conversation={messagesTarget}
          onClose={() => setMessagesTarget(null)}
        />
      ) : null}
    </div>
  );
}

function ConversationMessagesModal({
  uid,
  userId,
  conversation,
  onClose,
}: {
  uid: string;
  userId: string;
  conversation: AdminConversationRow;
  onClose: () => void;
}) {
  const [messages, setMessages] = useState<AdminConversationMessageRow[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const { panelRef, titleId } = useDialog({ open: true, onClose });

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const data = await listAdminConversationMessages(
          uid,
          conversation.id,
          getTokenForUser(userId),
        );
        if (active) setMessages(data);
      } catch (e) {
        if (active) setError(restErrorMessage(e, "Error desconocido"));
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [uid, userId, conversation.id]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/70 p-4 backdrop-blur-md"
      onClick={onClose}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="flex max-h-[calc(100dvh-2rem)] w-full max-w-2xl flex-col overflow-y-auto rounded-3xl border border-border bg-elevated p-6 shadow-2xl shadow-black/40"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4">
          <h2 id={titleId} className="text-lg font-medium text-foreground">
            {conversation.title ?? "Sin título"}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Cerrar"
            className="rounded-full p-1.5 text-muted transition-colors hover:bg-surface hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          >
            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
        <p className="mt-1 text-xs text-subtle">
          Vista de solo lectura — no se puede editar, calificar ni eliminar desde aquí.
        </p>

        {error ? (
          <div role="alert" className="mt-4 rounded-2xl border border-danger/30 bg-danger-bg px-3.5 py-2.5 text-xs text-danger">
            {error}
          </div>
        ) : loading ? (
          <div className="flex items-center justify-center py-10">
            <span className="text-sm text-muted">Cargando mensajes…</span>
          </div>
        ) : messages && messages.length === 0 ? (
          <div className="mt-4 rounded-2xl border border-border bg-surface/50 p-6 text-center text-xs text-muted">
            Esta conversación no tiene mensajes.
          </div>
        ) : (
          <ul className="mt-4 space-y-3">
            {messages?.map((m) => (
              <li key={m.id} className="rounded-2xl border border-border bg-surface/50 p-4">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wide text-subtle">
                    {ROLE_LABELS[m.role] ?? m.role}
                  </span>
                  <span className="text-[11px] text-subtle tabular-nums">{formatDateTime(m.createdAt)}</span>
                </div>
                <p className="mt-1.5 whitespace-pre-wrap text-sm text-foreground">{m.text}</p>
                {m.sources && m.sources.length > 0 ? (
                  <ul className="mt-2 list-inside list-disc text-xs text-muted">
                    {m.sources.map((source, i) => {
                      const title =
                        typeof source === "object" && source !== null && "title" in source
                          ? String((source as { title?: unknown }).title ?? "Fuente")
                          : "Fuente";
                      return <li key={i}>{title}</li>;
                    })}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        )}

        <div className="mt-5 flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="rounded-full px-4 py-2 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
          >
            Cerrar
          </button>
        </div>
      </div>
    </div>
  );
}
