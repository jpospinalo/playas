"use client";

import {
	createContext,
	useCallback,
	useContext,
	useEffect,
	useRef,
	useState,
	type ReactNode,
} from "react";
import {
	AUTH_SESSION_EXPIRED_EVENT,
	clearAuth,
	expireAuthSession,
	getStoredUser,
	getToken,
	getTokenExpiry,
	isAuthStorageEvent,
	rememberEmail,
	SESSION_EXPIRED_MESSAGE,
	setAuth,
	type AuthUser,
	type SessionExpiredDetail,
} from "@/lib/auth";
import { API_URL } from "@/lib/config";
import { readErrorDetail } from "@/lib/api";
import { withRestTimeout } from "@/lib/httpTimeout";

interface AuthContextValue {
	user: AuthUser | null;
	role: string | null;
	/** true mientras se resuelve el estado inicial de sesión desde localStorage */
	loading: boolean;
	/** Mensaje a mostrar en el login cuando la sesión se cerró por expiración, no por logout manual. */
	sessionExpiredMessage: string | null;
	signIn: (email: string, password: string) => Promise<void>;
	signUp: (
		email: string,
		password: string,
		displayName: string | null,
		userType: string | null,
	) => Promise<void>;
	signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Antelación con la que se renueva el token antes de que expire (RP-02). */
export const TOKEN_REFRESH_MARGIN_MS = 5 * 60 * 1000;
/** Espera antes de reintentar una renovación que falló por red o 5xx. */
export const TOKEN_REFRESH_RETRY_MS = 30 * 1000;

export function AuthProvider({ children }: { children: ReactNode }) {
	const [user, setUser] = useState<AuthUser | null>(null);
	// Usuario mostrado, legible desde los manejadores de eventos del efecto
	// de montaje (que no se re-suscriben en cada cambio de `user`).
	const currentUser = useRef<AuthUser | null>(null);
	useEffect(() => {
		currentUser.current = user;
	}, [user]);
	const [loading, setLoading] = useState(true);
	const [sessionExpiredMessage, setSessionExpiredMessage] = useState<string | null>(
		null,
	);
	const mounted = useRef(false);
	const generation = useRef(0);
	const observedToken = useRef<string | null>(null);
	const validationController = useRef<AbortController | null>(null);
	// Cambia cada vez que la sesión activa obtiene un token renovado (aquí o
	// en otra pestaña) para reprogramar la siguiente renovación.
	const [tokenVersion, setTokenVersion] = useState(0);
	const [refreshFailures, setRefreshFailures] = useState(0);
	const invalidateValidation = useCallback(() => {
		generation.current += 1;
		validationController.current?.abort();
		validationController.current = null;
	}, []);

	useEffect(() => {
		mounted.current = true;
		function handleSessionExpired(event: Event) {
			const detail = (event as CustomEvent<SessionExpiredDetail>).detail;
			invalidateValidation();
			observedToken.current = null;
			setUser(null);
			setLoading(false);
			setSessionExpiredMessage(detail?.message ?? SESSION_EXPIRED_MESSAGE);
		}

		async function validateSession() {
			const token = getToken();
			invalidateValidation();
			const currentGeneration = generation.current;
			observedToken.current = token;
			setUser(null);
			setSessionExpiredMessage(null);
			setLoading(Boolean(token));
			if (!token) return;
			const controller = new AbortController();
			validationController.current = controller;
			const canApplyResult = () => mounted.current &&
				generation.current === currentGeneration && getToken() === token;

			try {
				const res = await fetch(`${API_URL}/api/auth/me`, {
					headers: { Authorization: `Bearer ${token}` },
					signal: withRestTimeout(controller.signal),
				});
				if (!canApplyResult()) return;
				if (res.status === 401) {
					expireAuthSession(token, SESSION_EXPIRED_MESSAGE);
					return;
				}
				if (!res.ok) {
					// La caché está vinculada al token; nunca toma la identidad de
					// otra sesión durante un fallo transitorio de /me.
					if (canApplyResult()) setUser(getStoredUser());
					return;
				}
				const data = (await res.json()) as AuthUser;
				if (canApplyResult()) {
					setAuth(token, data);
					setUser(data);
				}
			} catch {
				if (canApplyResult()) setUser(getStoredUser());
			} finally {
				if (canApplyResult()) {
					validationController.current = null;
					setLoading(false);
				}
			}
		}

		function handleStorage(event: StorageEvent) {
			if (!isAuthStorageEvent(event) || getToken() === observedToken.current) return;
			// Otra pestaña renovó el token de la MISMA cuenta (RP-02): se adopta
			// sin volver a validar, para no desmontar el chat cada hora. La
			// caché solo se reutiliza si está ligada al token nuevo.
			const renewed = getStoredUser();
			if (renewed && observedToken.current !== null &&
				renewed.user_id === currentUser.current?.user_id) {
				observedToken.current = getToken();
				setTokenVersion((v) => v + 1);
				void revalidateInPlace(observedToken.current);
				return;
			}
			void validateSession();
		}

		// Revalida /me con el token adoptado sin ocultar la sesión mostrada:
		// el rol o el nombre pueden haber cambiado, pero el chat no debe
		// desmontarse si sigue siendo la misma cuenta.
		async function revalidateInPlace(token: string | null) {
			if (!token) return;
			const canApply = () => mounted.current && getToken() === token;
			try {
				const res = await fetch(`${API_URL}/api/auth/me`, {
					headers: { Authorization: `Bearer ${token}` },
					signal: withRestTimeout(),
				});
				if (!canApply()) return;
				if (res.status === 401) {
					expireAuthSession(token, SESSION_EXPIRED_MESSAGE);
					return;
				}
				if (!res.ok) return;
				const data = (await res.json()) as AuthUser;
				if (!canApply()) return;
				if (data.user_id !== currentUser.current?.user_id) {
					void validateSession();
					return;
				}
				setAuth(token, data);
				setUser((prev) =>
					prev && prev.role === data.role && prev.email === data.email &&
					prev.display_name === data.display_name &&
					(prev.user_type ?? null) === (data.user_type ?? null)
						? prev
						: data,
				);
			} catch {
				// Fallo transitorio: se conserva la identidad ya validada.
			}
		}
		window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, handleSessionExpired);
		window.addEventListener("storage", handleStorage);
		void validateSession();
		return () => {
			mounted.current = false;
			invalidateValidation();
			window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, handleSessionExpired);
			window.removeEventListener("storage", handleStorage);
		};
	}, [invalidateValidation]);

	// RP-02 — renueva el token poco antes de que expire mientras haya sesión.
	// Un 401 (sesión revocada, cuenta desactivada o tope de 7 días / 8 h
	// alcanzado) cierra la sesión; un fallo de red se reintenta.
	useEffect(() => {
		if (!user) return;
		const token = getToken();
		if (!token || token !== observedToken.current) return;
		const expiresAt = getTokenExpiry(token);
		if (expiresAt === null) return;
		const due = expiresAt - TOKEN_REFRESH_MARGIN_MS - Date.now();
		const delay = Math.max(due, refreshFailures > 0 ? TOKEN_REFRESH_RETRY_MS : 0);
		const controller = new AbortController();
		const timer = window.setTimeout(async () => {
			const stillCurrent = () => mounted.current && !controller.signal.aborted &&
				getToken() === token;
			try {
				const res = await fetch(`${API_URL}/api/auth/refresh`, {
					method: "POST",
					headers: { Authorization: `Bearer ${token}` },
					signal: withRestTimeout(controller.signal),
				});
				if (!stillCurrent()) return;
				if (res.status === 401) {
					expireAuthSession(token, SESSION_EXPIRED_MESSAGE);
					return;
				}
				if (!res.ok) {
					setRefreshFailures((n) => n + 1);
					return;
				}
				const data = (await res.json()) as AuthUser & { access_token: string };
				if (!stillCurrent() || data.user_id !== user.user_id) return;
				setAuth(data.access_token, user);
				observedToken.current = data.access_token;
				setRefreshFailures(0);
				setTokenVersion((v) => v + 1);
			} catch {
				if (stillCurrent()) setRefreshFailures((n) => n + 1);
			}
		}, delay);
		return () => {
			window.clearTimeout(timer);
			controller.abort();
		};
	}, [user, tokenVersion, refreshFailures]);

	function applyAuthentication(
		data: AuthUser & { access_token: string },
		initialGeneration: number,
		initialToken: string | null,
	) {
		if (!mounted.current || generation.current !== initialGeneration ||
			getToken() !== initialToken) return;
		const authUser: AuthUser = {
			user_id: data.user_id,
			email: data.email,
			display_name: data.display_name,
			user_type: data.user_type,
			role: data.role,
		};
		invalidateValidation();
		setAuth(data.access_token, authUser);
		observedToken.current = data.access_token;
		rememberEmail(data.email);
		setUser(authUser);
		setLoading(false);
		setSessionExpiredMessage(null);
	}

	async function signIn(email: string, password: string): Promise<void> {
		const initialGeneration = generation.current;
		const initialToken = getToken();
		const res = await fetch(`${API_URL}/api/auth/login`, {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({ email, password }),
			signal: withRestTimeout(),
		});
		if (!res.ok) {
			// Mismo mensaje de respaldo de siempre ("credenciales incorrectas"),
			// pero leído con `readErrorDetail`: nunca muestra un cuerpo JSON
			// serializado si el backend responde con una forma inesperada, y
			// evita duplicar la lógica de lectura de `detail`.
			throw new Error(
				await readErrorDetail(res, "Correo o contraseña incorrectos."),
			);
		}
		const data = (await res.json()) as AuthUser & { access_token: string };
		applyAuthentication(data, initialGeneration, initialToken);
	}

	async function signUp(
		email: string,
		password: string,
		displayName: string | null,
		userType: string | null,
	): Promise<void> {
		const initialGeneration = generation.current;
		const initialToken = getToken();
		const res = await fetch(`${API_URL}/api/auth/register`, {
			method: "POST",
			headers: { "Content-Type": "application/json" },
			body: JSON.stringify({
				email,
				password,
				display_name: displayName,
				user_type: userType,
			}),
			signal: withRestTimeout(),
		});
		if (!res.ok) {
			throw new Error(
				await readErrorDetail(res, "No se pudo completar el registro."),
			);
		}
		const data = (await res.json()) as AuthUser & { access_token: string };
		applyAuthentication(data, initialGeneration, initialToken);
	}

	async function signOut(): Promise<void> {
		const token = getToken();
		invalidateValidation();
		clearAuth();
		observedToken.current = null;
		setUser(null);
		setLoading(false);
		setSessionExpiredMessage(null);
		if (!token) return;
		// RP-02 — revoca el token en el servidor (rota session_version, lo que
		// cierra también las demás sesiones de la cuenta). El cierre local ya
		// ocurrió arriba: si el backend no responde, el usuario igual sale.
		try {
			await fetch(`${API_URL}/api/auth/logout`, {
				method: "POST",
				headers: { Authorization: `Bearer ${token}` },
				signal: withRestTimeout(),
			});
		} catch {
			// Mejor esfuerzo: un fallo de red no debe impedir el logout local.
		}
	}

	return (
		<AuthContext.Provider
			value={{
				user,
				role: user?.role ?? null,
				loading,
				sessionExpiredMessage,
				signIn,
				signUp,
				signOut,
			}}
		>
			{children}
		</AuthContext.Provider>
	);
}

export function useAuth(): AuthContextValue {
	const ctx = useContext(AuthContext);
	if (!ctx) {
		throw new Error("useAuth debe usarse dentro de <AuthProvider>");
	}
	return ctx;
}
