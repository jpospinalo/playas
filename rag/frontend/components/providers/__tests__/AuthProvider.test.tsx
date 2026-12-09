import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider, TOKEN_REFRESH_MARGIN_MS, useAuth } from "@/components/providers/AuthProvider";
import { clearAuth, getToken, setAuth, type AuthUser } from "@/lib/auth";

const A: AuthUser = { user_id: "A", email: "a@example.test", display_name: "A", role: "user" };
const B: AuthUser = { user_id: "B", email: "b@example.test", display_name: "B", role: "admin" };

function deferred<T>() {
	let resolve!: (value: T) => void;
	let reject!: (reason?: unknown) => void;
	const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
	return { promise, resolve, reject };
}

function response(user: AuthUser, status = 200): Response {
	return { ok: status === 200, status, json: async () => user } as Response;
}

function storage(key: string | null = "atlas_token", storageArea: Storage = localStorage) {
	window.dispatchEvent(new StorageEvent("storage", { key, storageArea }));
}

function mount() {
	return renderHook(() => useAuth(), {
		wrapper: ({ children }: { children: ReactNode }) => <AuthProvider>{children}</AuthProvider>,
	});
}

const fetchMock = vi.fn<typeof fetch>();
beforeEach(() => { localStorage.clear(); fetchMock.mockReset(); vi.stubGlobal("fetch", fetchMock); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); });

describe("AuthProvider — identidad entre pestañas", () => {
	it("valida la sesión inicial y conserva la caché ligada si hay un fallo transitorio", async () => {
		setAuth("token-A", A);
		fetchMock.mockRejectedValueOnce(new TypeError("offline"));
		const { result } = mount();
		await waitFor(() => expect(result.current.loading).toBe(false));
		expect(result.current.user).toEqual(A);
		expect(fetchMock).toHaveBeenCalledTimes(1);
	});

	it("oculta A al cambiar a B y solo publica B tras validar /me", async () => {
		setAuth("token-A", A);
		const pending = deferred<Response>();
		fetchMock.mockResolvedValueOnce(response(A)).mockReturnValueOnce(pending.promise);
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		act(() => { setAuth("token-B", B); storage(); });
		expect(result.current.user).toBeNull();
		expect(result.current.loading).toBe(true);
		await act(async () => { pending.resolve(response(B)); });
		await waitFor(() => expect(result.current.user).toEqual(B));
		expect(fetchMock.mock.calls[1][1]?.headers).toEqual({ Authorization: "Bearer token-B" });
	});

	it.each(["logout", "clear"])("limpia la identidad de otra pestaña con %s", async (kind) => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		act(() => { clearAuth(); storage(kind === "clear" ? null : "atlas_token"); });
		expect(result.current.user).toBeNull();
		expect(result.current.loading).toBe(false);
		expect(fetchMock).toHaveBeenCalledTimes(1);
	});

	it("no revalida por la escritura de usuario, otras claves o el mismo token", async () => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		act(() => { storage("atlas_user"); storage("theme"); storage(); storage(null); storage("atlas_token", sessionStorage); });
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(result.current.user).toEqual(A);
	});

	it("revalida una rotación de token aun con el mismo user_id", async () => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A)).mockResolvedValueOnce(response({ ...A, role: "admin" }));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		act(() => { setAuth("token-A2", A); storage(); });
		await waitFor(() => expect(result.current.role).toBe("admin"));
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it.each([401, 200])("descarta una respuesta tardía %s de A después de validar B", async (status) => {
		setAuth("token-A", A);
		const pendingA = deferred<Response>();
		fetchMock.mockReturnValueOnce(pendingA.promise).mockResolvedValueOnce(response(B));
		const { result } = mount();
		act(() => { setAuth("token-B", B); storage(); });
		await waitFor(() => expect(result.current.user).toEqual(B));
		await act(async () => { pendingA.resolve(response(A, status)); });
		expect(result.current.user).toEqual(B);
		expect(getToken()).toBe("token-B");
		expect(result.current.sessionExpiredMessage).toBeNull();
	});

	it("no copia una caché de A bajo B si /me de B falla", async () => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A)).mockRejectedValueOnce(new TypeError("offline"));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		act(() => { localStorage.setItem("atlas_token", "token-B"); storage(); });
		await waitFor(() => expect(result.current.loading).toBe(false));
		expect(result.current.user).toBeNull();
		expect(getToken()).toBe("token-B");
	});

	it("descarta JSON tardío y aborta la validación anterior", async () => {
		setAuth("token-A", A);
		const bodyA = deferred<AuthUser>();
		const jsonA = vi.fn(() => bodyA.promise);
		fetchMock.mockResolvedValueOnce({ ok: true, status: 200, json: jsonA } as unknown as Response).mockResolvedValueOnce(response(B));
		const { result } = mount();
		await waitFor(() => expect(jsonA).toHaveBeenCalled());
		const signal = fetchMock.mock.calls[0][1]?.signal;
		act(() => { setAuth("token-B", B); storage(); });
		await waitFor(() => expect(result.current.user).toEqual(B));
		expect(signal?.aborted).toBe(true);
		await act(async () => { bodyA.resolve(A); });
		expect(result.current.user).toEqual(B);
	});

	it("unmount aborta y un 401 posterior no borra el token persistido", async () => {
		setAuth("token-A", A);
		const pending = deferred<Response>();
		fetchMock.mockReturnValueOnce(pending.promise);
		const { unmount } = mount();
		const signal = fetchMock.mock.calls[0][1]?.signal;
		unmount();
		expect(signal?.aborted).toBe(true);
		await act(async () => { pending.resolve(response(A, 401)); });
		expect(getToken()).toBe("token-A");
	});

	it("un 401 de la validación vigente cierra la sesión y termina la carga", async () => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A, 401));
		const { result } = mount();
		await waitFor(() => expect(result.current.loading).toBe(false));
		expect(result.current.user).toBeNull();
		expect(result.current.sessionExpiredMessage).toContain("expiró");
		expect(getToken()).toBeNull();
	});

	it("logout local aborta /me y su respuesta no restaura la sesión", async () => {
		setAuth("token-A", A);
		const pending = deferred<Response>();
		fetchMock.mockReturnValueOnce(pending.promise);
		const { result } = mount();
		const signal = fetchMock.mock.calls[0][1]?.signal;
		await act(async () => { await result.current.signOut(); });
		expect(signal?.aborted).toBe(true);
		await act(async () => { pending.resolve(response(A)); });
		expect(result.current.user).toBeNull();
		expect(result.current.loading).toBe(false);
		expect(getToken()).toBeNull();
	});

	it("logout revoca el token en el servidor después de limpiar la sesión local", async () => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		const revoke = deferred<Response>();
		fetchMock.mockReturnValueOnce(revoke.promise);
		let logout!: Promise<void>;
		act(() => { logout = result.current.signOut(); });
		expect(result.current.user).toBeNull();
		expect(getToken()).toBeNull();
		const [url, init] = fetchMock.mock.calls[1];
		expect(String(url)).toMatch(/\/api\/auth\/logout$/);
		expect(init?.method).toBe("POST");
		expect(init?.headers).toEqual({ Authorization: "Bearer token-A" });
		await act(async () => { revoke.resolve({ ok: true, status: 204 } as Response); await logout; });
		expect(result.current.user).toBeNull();
	});

	it("logout local termina aunque falle la revocación en el servidor", async () => {
		setAuth("token-A", A);
		fetchMock.mockResolvedValueOnce(response(A)).mockRejectedValueOnce(new TypeError("offline"));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		await act(async () => { await result.current.signOut(); });
		expect(result.current.user).toBeNull();
		expect(getToken()).toBeNull();
		expect(result.current.sessionExpiredMessage).toBeNull();
	});

	it("logout sin token no llama al servidor", async () => {
		const { result } = mount();
		await waitFor(() => expect(result.current.loading).toBe(false));
		await act(async () => { await result.current.signOut(); });
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it("un login tardío no reemplaza la sesión B confirmada desde otra pestaña", async () => {
		const pendingLogin = deferred<Response>();
		fetchMock.mockReturnValueOnce(pendingLogin.promise).mockResolvedValueOnce(response(B));
		const { result } = mount();
		let login!: Promise<void>;
		act(() => { login = result.current.signIn(A.email, "synthetic"); });
		act(() => { setAuth("token-B", B); storage(); });
		await waitFor(() => expect(result.current.user).toEqual(B));
		await act(async () => {
			pendingLogin.resolve({ ok: true, status: 200, json: async () => ({ ...A, access_token: "token-A" }) } as Response);
			await login;
		});
		expect(result.current.user).toEqual(B);
		expect(getToken()).toBe("token-B");
	});

	it("StrictMode conserva la validación actual frente a un 401 del primer montaje", async () => {
		setAuth("token-A", A);
		const stale = deferred<Response>();
		fetchMock.mockReturnValueOnce(stale.promise).mockResolvedValueOnce(response(A));
		const { result } = renderHook(() => useAuth(), {
			reactStrictMode: true,
			wrapper: ({ children }: { children: ReactNode }) => <AuthProvider>{children}</AuthProvider>,
		});
		expect(fetchMock).toHaveBeenCalledTimes(2);
		await waitFor(() => expect(result.current.user).toEqual(A));
		expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
		await act(async () => { stale.resolve(response(A, 401)); });
		expect(result.current.user).toEqual(A);
		expect(getToken()).toBe("token-A");
		expect(result.current.sessionExpiredMessage).toBeNull();
	});
});

/** JWT sintético (sin firma válida) cuyo `exp` vence en `msFromNow`. */
function jwtExpiringIn(msFromNow: number, tag: string): string {
	const encode = (value: object) =>
		btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
	const exp = Math.floor((Date.now() + msFromNow) / 1000);
	return `${encode({ alg: "HS256" })}.${encode({ sub: tag, exp })}.firma`;
}

const ALMOST_DUE = TOKEN_REFRESH_MARGIN_MS + 1000;
const ONE_HOUR = 60 * 60 * 1000;

describe("AuthProvider — renovación del token (RP-02)", () => {
	it("renueva el token antes de expirar sin cambiar la identidad mostrada", async () => {
		const oldToken = jwtExpiringIn(ALMOST_DUE, "viejo");
		const newToken = jwtExpiringIn(ONE_HOUR, "nuevo");
		setAuth(oldToken, A);
		fetchMock
			.mockResolvedValueOnce(response(A))
			.mockResolvedValueOnce({
				ok: true, status: 200, json: async () => ({ ...A, access_token: newToken }),
			} as Response);
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		await waitFor(() => expect(getToken()).toBe(newToken), { timeout: 3000 });
		const [url, init] = fetchMock.mock.calls[1];
		expect(String(url)).toMatch(/\/api\/auth\/refresh$/);
		expect(init?.method).toBe("POST");
		expect(init?.headers).toEqual({ Authorization: `Bearer ${oldToken}` });
		expect(result.current.user).toEqual(A);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it("cierra la sesión si el servidor rechaza la renovación con 401", async () => {
		setAuth(jwtExpiringIn(ALMOST_DUE, "viejo"), A);
		fetchMock.mockResolvedValueOnce(response(A)).mockResolvedValueOnce(response(A, 401));
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		await waitFor(() => expect(result.current.user).toBeNull(), { timeout: 3000 });
		expect(result.current.sessionExpiredMessage).toContain("expiró");
		expect(getToken()).toBeNull();
	});

	it("adopta el token que otra pestaña renovó sin ocultar la sesión mientras revalida", async () => {
		const oldToken = jwtExpiringIn(ONE_HOUR, "viejo");
		const newToken = jwtExpiringIn(ONE_HOUR, "nuevo");
		setAuth(oldToken, A);
		const pending = deferred<Response>();
		fetchMock.mockResolvedValueOnce(response(A)).mockReturnValueOnce(pending.promise);
		const { result } = mount();
		await waitFor(() => expect(result.current.user).toEqual(A));
		const shown = result.current.user;
		act(() => { setAuth(newToken, A); storage(); });
		expect(result.current.user).toBe(shown);
		expect(result.current.loading).toBe(false);
		expect(fetchMock.mock.calls[1][1]?.headers).toEqual({ Authorization: `Bearer ${newToken}` });
		await act(async () => { pending.resolve(response(A)); });
		expect(result.current.user).toBe(shown);
	});
});

describe("AuthProvider.signUp", () => {
	it("propaga el mensaje del backend cuando el correo ya existe", async () => {
		fetchMock.mockResolvedValueOnce(
			new Response(JSON.stringify({ detail: "Este correo ya está registrado." }), {
				status: 409,
				headers: { "Content-Type": "application/json" },
			}),
		);

		const { result } = mount();
		await waitFor(() => expect(result.current.loading).toBe(false));

		await expect(
			result.current.signUp("duplicado@example.test", "synthetic-password", null, null),
		).rejects.toThrow("Este correo ya está registrado.");
	});

	it("descarta un registro que termina después de cerrar la sesión", async () => {
		const pending = deferred<Response>();
		fetchMock.mockReturnValueOnce(pending.promise);
		const { result } = mount();
		await waitFor(() => expect(result.current.loading).toBe(false));

		const registration = result.current.signUp(A.email, "synthetic-password", "A", null);
		await act(async () => { await result.current.signOut(); });
		await act(async () => {
			pending.resolve(new Response(JSON.stringify({ ...A, access_token: "token-A" })));
			await registration;
		});
		expect(result.current.user).toBeNull();
		expect(getToken()).toBeNull();
	});
});
