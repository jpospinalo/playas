/**
 * Gestión de sesión JWT en el cliente.
 * El token y los datos del usuario se almacenan en localStorage.
 */

const TOKEN_KEY = "atlas_token";
const USER_KEY = "atlas_user";
const LAST_EMAIL_KEY = "atlas_last_email";

/**
 * Evento disparado en `window` cuando una llamada autenticada descubre que la
 * sesión activa ya no es válida (401 del backend). `AuthProvider` lo escucha
 * para limpiar el usuario en memoria y mostrar el login de nuevo.
 */
export const AUTH_SESSION_EXPIRED_EVENT = "atlas:session-expired";

/**
 * Mensaje por defecto mostrado en el login cuando la sesión se cerró por
 * expiración/invalidez, no por logout manual. Único punto de definición:
 * lib/api.ts y AuthProvider.tsx lo importan en vez de duplicarlo.
 */
export const SESSION_EXPIRED_MESSAGE = "Tu sesión expiró. Inicia sesión nuevamente.";

export interface SessionExpiredDetail {
	message: string;
}

export interface AuthUser {
	user_id: string;
	email: string;
	display_name: string | null;
	user_type?: string | null;
	role: string;
}

export function getToken(): string | null {
	if (typeof window === "undefined") return null;
	return localStorage.getItem(TOKEN_KEY);
}

export function setAuth(token: string, user: AuthUser): void {
	localStorage.setItem(TOKEN_KEY, token);
	// La caché solo es reutilizable con la sesión que confirmó esta identidad.
	localStorage.setItem(USER_KEY, JSON.stringify({ token, user }));
}

/** Solo los cambios de token en localStorage pueden cambiar la sesión. */
export function isAuthStorageEvent(event: StorageEvent): boolean {
	return event.storageArea === localStorage &&
		(event.key === TOKEN_KEY || event.key === null);
}

export function clearAuth(): void {
	localStorage.removeItem(TOKEN_KEY);
	localStorage.removeItem(USER_KEY);
}

/**
 * Invalida la sesión actual, pero solo si `expectedToken` (el token que hizo
 * la llamada que recibió el 401, o `null` cuando un flujo autenticado
 * descubre que ya no hay token en absoluto) sigue coincidiendo con el estado
 * actual de `getToken()`. Esto hace la operación segura frente a carreras
 * entre sesiones: una respuesta 401 tardía de una solicitud lanzada por el
 * usuario A no debe poder cerrar la sesión del usuario B si este ya inició
 * sesión después, en la misma pestaña, sin recargar. `expectedToken: null`
 * cubre el caso de que el token haya desaparecido de localStorage (p. ej.
 * otra pestaña cerró sesión): solo se aplica si `getToken()` también es
 * `null` en este momento, es decir, si nadie volvió a iniciar sesión mientras
 * tanto.
 *
 * Devuelve `true` si efectivamente cerró la sesión activa (y notificó vía
 * `AUTH_SESSION_EXPIRED_EVENT`); `false` si no hizo nada porque el token ya
 * no coincidía con el actual.
 */
export function expireAuthSession(
	expectedToken: string | null,
	message: string = SESSION_EXPIRED_MESSAGE,
): boolean {
	if (typeof window === "undefined") return false;
	if (getToken() !== expectedToken) return false;
	clearAuth();
	window.dispatchEvent(
		new CustomEvent<SessionExpiredDetail>(AUTH_SESSION_EXPIRED_EVENT, {
			detail: { message },
		}),
	);
	return true;
}

function readBoundIdentity(): { token: string; user: AuthUser } | null {
	if (typeof window === "undefined") return null;
	const raw = localStorage.getItem(USER_KEY);
	if (!raw) return null;
	try {
		const cached = JSON.parse(raw) as { token?: unknown; user?: AuthUser } | null;
		const token = getToken();
		// Las versiones anteriores guardaban solo AuthUser, sin vínculo de
		// sesión: /me debe confirmarlo antes de reutilizar esa caché heredada.
		if (!token || !cached || typeof cached.token !== "string" ||
			cached.token !== token || !cached.user) return null;
		const user = cached.user;
		if (typeof user.user_id !== "string" || typeof user.email !== "string" ||
			typeof user.role !== "string" ||
			(user.display_name !== null && typeof user.display_name !== "string")) return null;
		return { token: cached.token, user };
	} catch {
		return null;
	}
}

/**
 * Instante de expiración (`exp`, en ms) del JWT, leído sin verificar la
 * firma: solo sirve para programar su renovación, nunca para autorizar.
 */
export function getTokenExpiry(token: string): number | null {
	const part = token.split(".")[1];
	if (!part) return null;
	try {
		const json = atob(part.replace(/-/g, "+").replace(/_/g, "/"));
		const exp = (JSON.parse(json) as { exp?: unknown }).exp;
		return typeof exp === "number" && Number.isFinite(exp) ? exp * 1000 : null;
	} catch {
		return null;
	}
}

export function getStoredUser(): AuthUser | null {
	return readBoundIdentity()?.user ?? null;
}

/**
 * Credencial de la misma identidad mostrada, sin mezclar lecturas de sesión.
 * Es coherencia de UI; el backend sigue verificando JWT, roles y propiedad.
 */
export function getTokenForUser(expectedUserId: string): string | null {
	const cached = readBoundIdentity();
	return cached?.user.user_id === expectedUserId ? cached.token : null;
}

/**
 * Recuerda el último correo usado para iniciar sesión, para precargarlo
 * en el formulario de login la próxima vez (el usuario solo escribe la
 * contraseña). Se conserva incluso después de cerrar sesión.
 */
export function rememberEmail(email: string): void {
	localStorage.setItem(LAST_EMAIL_KEY, email);
}

export function getLastEmail(): string {
	if (typeof window === "undefined") return "";
	return localStorage.getItem(LAST_EMAIL_KEY) ?? "";
}
