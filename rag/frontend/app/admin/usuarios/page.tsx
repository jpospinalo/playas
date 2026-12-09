"use client";

import { useAuth } from "@/components/providers/AuthProvider";
import { getTokenForUser } from "@/lib/auth";
import Link from "next/link";
import { useCallback, useEffect, useId, useState } from "react";
import {
  type AdminUserRow,
  closeAdminUserSessions,
  createAdminUser,
  listAdminUsers,
  setAdminUserStatus,
  updateAdminUserPassword,
} from "@/lib/api";
import { useDialog } from "@/components/common/useDialog";
import { restErrorMessage } from "@/lib/httpTimeout";

const PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 300;

const STATUS_STYLES: Record<string, string> = {
  active: "bg-accent-soft text-accent border-accent/20",
  inactive: "bg-surface text-subtle border-border",
};

function StatusBadge({ isActive }: { isActive: boolean }) {
  const style = STATUS_STYLES[isActive ? "active" : "inactive"];
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${style}`}
    >
      {isActive ? "Activo" : "Desactivado"}
    </span>
  );
}

const ROLE_STYLES: Record<string, string> = {
  "super-admin": "bg-foreground/8 text-foreground border-foreground/15",
  admin: "bg-accent-soft text-accent border-accent/20",
  user: "bg-surface text-muted border-border",
};

const ROLE_LABELS: Record<string, string> = {
  "super-admin": "Super Admin",
  admin: "Administrador",
  user: "Usuario",
};

function RoleBadge({ role }: { role: string }) {
  const style = ROLE_STYLES[role] ?? ROLE_STYLES.user;
  const label = ROLE_LABELS[role] ?? role;
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${style}`}
    >
      {label}
    </span>
  );
}

function formatDate(iso: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("es-CO", { dateStyle: "medium" }).format(d);
}

const modalInputClass =
  "mt-1 block w-full rounded-2xl border border-border bg-surface px-3.5 py-2.5 text-sm text-foreground transition-[border-color,box-shadow] duration-150 focus:border-accent focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-soft)]";

const modalInputMonoClass =
  "mt-1 block w-full rounded-2xl border border-border bg-surface px-3.5 py-2.5 font-mono text-sm text-foreground transition-[border-color,box-shadow] duration-150 focus:border-accent focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-soft)]";

export default function UsuariosPage() {
  const { user } = useAuth();
  const userId = user?.user_id ?? "";
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [searchInput, setSearchInput] = useState("");
  const [q, setQ] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | "active" | "inactive">("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [pwdTarget, setPwdTarget] = useState<AdminUserRow | null>(null);
  const [statusTarget, setStatusTarget] = useState<AdminUserRow | null>(null);
  const [sessionsTarget, setSessionsTarget] = useState<AdminUserRow | null>(null);

  // Debounce de la búsqueda: reinicia a la página 1 al cambiar cualquier filtro.
  useEffect(() => {
    const id = setTimeout(() => {
      setQ(searchInput.trim());
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(id);
  }, [searchInput]);

  const refresh = useCallback(async () => {
    try {
      const data = await listAdminUsers(
        {
          page,
          pageSize: PAGE_SIZE,
          q: q || undefined,
          role: roleFilter || undefined,
          status: statusFilter || undefined,
        },
        getTokenForUser(userId),
      );
      setUsers(data.items);
      setTotal(data.total);
      setError(null);
    } catch (e) {
      setError(restErrorMessage(e, "Error desconocido"));
    } finally {
      setLoading(false);
    }
  }, [userId, page, q, roleFilter, statusFilter]);

  useEffect(() => {
    // Sincroniza la lista con la API al entrar, cambiar de usuario o de filtros, conservando el estado de error y carga.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refresh();
  }, [refresh]);

  function showBanner(msg: string) {
    setBanner(msg);
    setTimeout(() => setBanner(null), 4000);
  }

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="max-w-4xl space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-3xl font-medium tracking-tight text-foreground" style={{ letterSpacing: "-0.02em" }}>
            Usuarios
          </h1>
          <p className="mt-1.5 text-sm text-muted">
            {loading
              ? "Cargando…"
              : `${total} usuario${total !== 1 ? "s" : ""} registrado${total !== 1 ? "s" : ""}`}
          </p>
          <p className="mt-1 text-xs text-subtle">
            Los roles se asignan manualmente desde la consola de administración.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setCreateOpen(true)}
          className="inline-flex items-center gap-1.5 rounded-full bg-accent px-4 py-2 text-xs font-medium text-accent-fg transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-background"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            width="12"
            height="12"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M12 5v14M5 12h14" />
          </svg>
          Crear usuario
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Buscar por email o nombre…"
          aria-label="Buscar usuarios"
          className="min-w-[14rem] flex-1 rounded-full border border-border bg-surface px-4 py-2 text-sm text-foreground transition-[border-color,box-shadow] duration-150 focus:border-accent focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-soft)]"
        />
        <select
          value={roleFilter}
          onChange={(e) => {
            setRoleFilter(e.target.value);
            setPage(1);
          }}
          aria-label="Filtrar por rol"
          className="rounded-full border border-border bg-surface px-3.5 py-2 text-xs text-foreground focus:border-accent focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-soft)]"
        >
          <option value="">Todos los roles</option>
          <option value="user">Usuario</option>
          <option value="admin">Administrador</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as "" | "active" | "inactive");
            setPage(1);
          }}
          aria-label="Filtrar por estado"
          className="rounded-full border border-border bg-surface px-3.5 py-2 text-xs text-foreground focus:border-accent focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-soft)]"
        >
          <option value="">Todos los estados</option>
          <option value="active">Activas</option>
          <option value="inactive">Desactivadas</option>
        </select>
      </div>

      {banner ? (
        <div role="status" className="rounded-full border border-accent/30 bg-accent-soft px-4 py-2 text-sm text-accent">
          {banner}
        </div>
      ) : null}

      {error ? (
        <div role="alert" className="rounded-2xl border border-border bg-elevated/40 p-6 text-sm text-muted">
          Error: {error}
        </div>
      ) : loading ? (
        <div className="flex items-center justify-center py-16">
          <span className="text-sm text-muted">Cargando usuarios…</span>
        </div>
      ) : users.length === 0 ? (
        <div className="rounded-2xl border border-border bg-elevated/40 p-8 text-center text-sm text-muted">
          {q || roleFilter || statusFilter
            ? "Ningún usuario coincide con los filtros."
            : "No hay usuarios registrados."}
        </div>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-border bg-elevated/40 backdrop-blur-sm">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-border text-sm">
              <caption className="sr-only">Usuarios registrados</caption>
              <thead>
                <tr className="bg-surface/50">
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Email</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Nombre</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Rol</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Estado</th>
                  <th scope="col" className="px-4 py-3 text-left text-[11px] font-medium text-subtle">Registro</th>
                  <th scope="col" className="px-4 py-3 text-right text-[11px] font-medium text-subtle">Acciones</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {users.map((u) => (
                  <tr key={u.uid} className="transition-colors hover:bg-surface/40">
                    <td className="px-4 py-3 text-xs text-foreground">
                      <span className="font-mono">{u.email}</span>
                    </td>
                    <td className="px-4 py-3 text-xs text-muted">
                      {u.displayName ?? <span className="italic text-subtle">—</span>}
                    </td>
                    <td className="px-4 py-3">
                      <RoleBadge role={u.role} />
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge isActive={u.isActive} />
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-muted tabular-nums">
                      {formatDate(u.createdAt)}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">
                      <div className="flex justify-end gap-1.5">
                        <Link
                          href={`/admin/usuarios/${u.uid}/conversaciones?email=${encodeURIComponent(u.email)}`}
                          className="rounded-full border border-border px-3 py-1 text-xs text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                        >
                          Ver conversaciones
                        </Link>
                        <button
                          type="button"
                          onClick={() => setPwdTarget(u)}
                          className="rounded-full border border-border px-3 py-1 text-xs text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                        >
                          Cambiar contraseña
                        </button>
                        {u.role === "user" ? (
                          <>
                            <button
                              type="button"
                              onClick={() => setSessionsTarget(u)}
                              className="rounded-full border border-border px-3 py-1 text-xs text-muted transition-colors hover:bg-elevated hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                            >
                              Cerrar sesiones
                            </button>
                            <button
                              type="button"
                              onClick={() => setStatusTarget(u)}
                              className={`rounded-full border px-3 py-1 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${
                                u.isActive
                                  ? "border-danger/30 text-danger hover:bg-danger-bg"
                                  : "border-border text-muted hover:bg-elevated hover:text-foreground"
                              }`}
                            >
                              {u.isActive ? "Desactivar" : "Reactivar"}
                            </button>
                          </>
                        ) : null}
                      </div>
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

      {createOpen ? (
        <CreateUserModal
          onClose={() => setCreateOpen(false)}
          onCreated={(u) => {
            setCreateOpen(false);
            showBanner(`Usuario ${u.email} creado.`);
            refresh();
          }}
        />
      ) : null}

      {statusTarget ? (
        <StatusConfirmModal
          target={statusTarget}
          onClose={() => setStatusTarget(null)}
          onUpdated={(updated) => {
            const wasActive = statusTarget.isActive;
            setStatusTarget(null);
            setUsers((prev) => prev.map((u) => (u.uid === updated.uid ? updated : u)));
            showBanner(
              wasActive ? `Cuenta ${updated.email} desactivada.` : `Cuenta ${updated.email} reactivada.`,
            );
          }}
        />
      ) : null}

      {sessionsTarget ? (
        <CloseSessionsModal
          target={sessionsTarget}
          onClose={() => setSessionsTarget(null)}
          onClosed={() => {
            const email = sessionsTarget.email;
            setSessionsTarget(null);
            showBanner(`Sesiones de ${email} cerradas.`);
          }}
        />
      ) : null}

      {pwdTarget ? (
        <ChangePasswordModal
          target={pwdTarget}
          onClose={() => setPwdTarget(null)}
          onUpdated={() => {
            const email = pwdTarget.email;
            setPwdTarget(null);
            showBanner(`Contraseña actualizada para ${email}.`);
          }}
        />
      ) : null}
    </div>
  );
}

function ModalShell({
  children,
  onClose,
  panelRef,
  titleId,
  closeBlocked,
  closeOnBackdrop = true,
}: {
  children: React.ReactNode;
  onClose: () => void;
  panelRef: React.RefObject<HTMLDivElement | null>;
  titleId: string;
  closeBlocked: boolean;
  /** false: un clic fuera del panel no cierra el modal (solo sus botones). */
  closeOnBackdrop?: boolean;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/70 p-4 backdrop-blur-md"
      onClick={closeOnBackdrop && !closeBlocked ? onClose : undefined}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="w-full max-w-md max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-3xl border border-border bg-elevated p-6 shadow-2xl shadow-black/40"
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </div>
    </div>
  );
}

function PasswordToggleButton({
  visible,
  onToggle,
}: {
  visible: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      className="absolute inset-y-0 right-0 flex items-center px-3 text-subtle transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
      aria-label={visible ? "Ocultar contraseña" : "Mostrar contraseña"}
    >
      {visible ? (
        <svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24" />
          <line x1="1" y1="1" x2="23" y2="23" />
        </svg>
      ) : (
        <svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
      )}
    </button>
  );
}

function CreateUserModal({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (u: AdminUserRow) => void;
}) {
  const { user } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [showPwd, setShowPwd] = useState(false);
  const [displayName, setDisplayName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const passwordId = useId();
  // Este modal está siempre "abierto" mientras existe (el padre lo desmonta
  // al cerrar, en vez de ocultarlo con `open`), así que `open: true` es
  // correcto aquí: el hook igual reclama foco inicial y el trap de foco.
  // Solo se cierra con "Cancelar" o al crear: ni un clic fuera del panel ni
  // Escape lo cierran, para no perder por accidente lo ya escrito.
  const { panelRef, titleId } = useDialog({ open: true, onClose, closeBlocked: true });

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (password !== confirm) {
      setErr("Las contraseñas no coinciden.");
      return;
    }
    setErr(null);
    setSubmitting(true);
    try {
      const u = await createAdminUser({
        email: email.trim(),
        password,
        displayName: displayName.trim() || null,
      }, getTokenForUser(user?.user_id ?? ""));
      onCreated(u);
    } catch (ex) {
      setErr(restErrorMessage(ex, "Error desconocido"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalShell
      onClose={onClose}
      panelRef={panelRef}
      titleId={titleId}
      closeBlocked={submitting}
      closeOnBackdrop={false}
    >
      <h2 id={titleId} className="text-lg font-medium text-foreground">Crear usuario</h2>
      <p className="mt-1.5 text-xs text-muted">
        El usuario se creará con rol <code className="font-mono text-foreground">user</code>.
      </p>
      <form onSubmit={handleSubmit} className="mt-5 space-y-3.5">
        <label className="block text-xs font-medium text-muted">
          Email
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className={modalInputClass}
          />
        </label>
        <div className="block text-xs font-medium text-muted">
          <label htmlFor={passwordId}>Contraseña</label>
          <div className="relative mt-1">
            <input
              id={passwordId}
              type={showPwd ? "text" : "password"}
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={`${modalInputMonoClass} pr-11`}
            />
            <PasswordToggleButton visible={showPwd} onToggle={() => setShowPwd((v) => !v)} />
          </div>
        </div>
        <label className="block text-xs font-medium text-muted">
          Confirmar contraseña
          <input
            type={showPwd ? "text" : "password"}
            required
            minLength={8}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className={`${modalInputMonoClass} ${confirm && confirm !== password ? "border-danger focus:border-danger focus:shadow-[0_0_0_3px_var(--danger-bg)]" : ""}`}
          />
          {confirm && confirm !== password ? (
            <span className="mt-1 block text-[11px] text-danger">No coincide.</span>
          ) : null}
        </label>
        <label className="block text-xs font-medium text-muted">
          Nombre <span className="text-subtle">(opcional)</span>
          <input
            type="text"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            className={modalInputClass}
          />
        </label>

        {err ? (
          <div role="alert" className="rounded-2xl border border-danger/30 bg-danger-bg px-3.5 py-2.5 text-xs text-danger">
            {err}
          </div>
        ) : null}

        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-full px-4 py-2 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
          >
            Cancelar
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="rounded-full bg-accent px-4 py-2 text-xs font-medium text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
          >
            {submitting ? "Creando…" : "Crear"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

function ChangePasswordModal({
  target,
  onClose,
  onUpdated,
}: {
  target: AdminUserRow;
  onClose: () => void;
  onUpdated: () => void;
}) {
  const { user } = useAuth();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [showPwd, setShowPwd] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const passwordId = useId();
  const { panelRef, titleId } = useDialog({ open: true, onClose, closeBlocked: submitting });

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (password !== confirm) {
      setErr("Las contraseñas no coinciden.");
      return;
    }
    setErr(null);
    setSubmitting(true);
    try {
      await updateAdminUserPassword(target.uid, password, getTokenForUser(user?.user_id ?? ""));
      onUpdated();
    } catch (ex) {
      setErr(restErrorMessage(ex, "Error desconocido"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalShell onClose={onClose} panelRef={panelRef} titleId={titleId} closeBlocked={submitting}>
      <h2 id={titleId} className="text-lg font-medium text-foreground">Cambiar contraseña</h2>
      <p className="mt-1.5 text-xs text-muted">
        Para <span className="font-mono text-foreground">{target.email}</span>. El cambio
        es inmediato y no envía notificaciones.
      </p>
      <form onSubmit={handleSubmit} className="mt-5 space-y-3.5">
        <div className="block text-xs font-medium text-muted">
          <label htmlFor={passwordId}>Nueva contraseña</label>
          <div className="relative mt-1">
            <input
              id={passwordId}
              type={showPwd ? "text" : "password"}
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoFocus
              className={`${modalInputMonoClass} pr-11`}
            />
            <PasswordToggleButton visible={showPwd} onToggle={() => setShowPwd((v) => !v)} />
          </div>
        </div>
        <label className="block text-xs font-medium text-muted">
          Confirmar contraseña
          <input
            type={showPwd ? "text" : "password"}
            required
            minLength={8}
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className={`${modalInputMonoClass} ${confirm && confirm !== password ? "border-danger focus:border-danger focus:shadow-[0_0_0_3px_var(--danger-bg)]" : ""}`}
          />
          {confirm && confirm !== password ? (
            <span className="mt-1 block text-[11px] text-danger">No coincide.</span>
          ) : null}
        </label>

        {err ? (
          <div role="alert" className="rounded-2xl border border-danger/30 bg-danger-bg px-3.5 py-2.5 text-xs text-danger">
            {err}
          </div>
        ) : null}

        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-full px-4 py-2 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
          >
            Cancelar
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="rounded-full bg-accent px-4 py-2 text-xs font-medium text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
          >
            {submitting ? "Actualizando…" : "Actualizar"}
          </button>
        </div>
      </form>
    </ModalShell>
  );
}

function StatusConfirmModal({
  target,
  onClose,
  onUpdated,
}: {
  target: AdminUserRow;
  onClose: () => void;
  onUpdated: (u: AdminUserRow) => void;
}) {
  const { user } = useAuth();
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const { panelRef, titleId } = useDialog({ open: true, onClose, closeBlocked: submitting });
  const willDeactivate = target.isActive;

  async function handleConfirm() {
    setErr(null);
    setSubmitting(true);
    try {
      const updated = await setAdminUserStatus(
        target.uid,
        !willDeactivate,
        getTokenForUser(user?.user_id ?? ""),
      );
      onUpdated(updated);
    } catch (ex) {
      setErr(restErrorMessage(ex, "Error desconocido"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalShell onClose={onClose} panelRef={panelRef} titleId={titleId} closeBlocked={submitting}>
      <h2 id={titleId} className="text-lg font-medium text-foreground">
        {willDeactivate ? "Desactivar cuenta" : "Reactivar cuenta"}
      </h2>
      <p className="mt-1.5 text-xs text-muted">
        {willDeactivate ? (
          <>
            La cuenta <span className="font-mono text-foreground">{target.email}</span> no podrá
            iniciar sesión y sus sesiones vigentes dejarán de servir de inmediato.
          </>
        ) : (
          <>
            La cuenta <span className="font-mono text-foreground">{target.email}</span> podrá
            volver a iniciar sesión con su contraseña actual.
          </>
        )}
      </p>

      {err ? (
        <div role="alert" className="mt-3.5 rounded-2xl border border-danger/30 bg-danger-bg px-3.5 py-2.5 text-xs text-danger">
          {err}
        </div>
      ) : null}

      <div className="mt-5 flex justify-end gap-2">
        <button
          type="button"
          onClick={onClose}
          disabled={submitting}
          className="rounded-full px-4 py-2 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
        >
          Cancelar
        </button>
        <button
          type="button"
          onClick={handleConfirm}
          disabled={submitting}
          className={`rounded-full px-4 py-2 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated ${
            willDeactivate
              ? "bg-danger text-surface hover:opacity-90"
              : "bg-accent text-accent-fg hover:bg-accent-hover"
          }`}
        >
          {submitting ? "Aplicando…" : willDeactivate ? "Desactivar" : "Reactivar"}
        </button>
      </div>
    </ModalShell>
  );
}

function CloseSessionsModal({
  target,
  onClose,
  onClosed,
}: {
  target: AdminUserRow;
  onClose: () => void;
  onClosed: () => void;
}) {
  const { user } = useAuth();
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const { panelRef, titleId } = useDialog({ open: true, onClose, closeBlocked: submitting });

  async function handleConfirm() {
    setErr(null);
    setSubmitting(true);
    try {
      await closeAdminUserSessions(target.uid, getTokenForUser(user?.user_id ?? ""));
      onClosed();
    } catch (ex) {
      setErr(restErrorMessage(ex, "Error desconocido"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalShell onClose={onClose} panelRef={panelRef} titleId={titleId} closeBlocked={submitting}>
      <h2 id={titleId} className="text-lg font-medium text-foreground">Cerrar sesiones</h2>
      <p className="mt-1.5 text-xs text-muted">
        Todas las sesiones vigentes de <span className="font-mono text-foreground">{target.email}</span>{" "}
        dejarán de servir de inmediato. Su contraseña no cambia.
      </p>

      {err ? (
        <div role="alert" className="mt-3.5 rounded-2xl border border-danger/30 bg-danger-bg px-3.5 py-2.5 text-xs text-danger">
          {err}
        </div>
      ) : null}

      <div className="mt-5 flex justify-end gap-2">
        <button
          type="button"
          onClick={onClose}
          disabled={submitting}
          className="rounded-full px-4 py-2 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
        >
          Cancelar
        </button>
        <button
          type="button"
          onClick={handleConfirm}
          disabled={submitting}
          className="rounded-full bg-accent px-4 py-2 text-xs font-medium text-accent-fg transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-elevated"
        >
          {submitting ? "Cerrando…" : "Cerrar sesiones"}
        </button>
      </div>
    </ModalShell>
  );
}
