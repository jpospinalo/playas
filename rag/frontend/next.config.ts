import path from "path";
import { config as loadEnv } from "dotenv";
import type { NextConfig } from "next";
import { normalizeApiUrl } from "./lib/config";

// Cargar variables de entorno desde el .env raíz del monorepo.
// Esto permite tener un único .env compartido entre el backend (Python)
// y el frontend (Next.js) en lugar de archivos separados.
loadEnv({ path: path.resolve(__dirname, "../.env") });

const nextConfig: NextConfig = {
	output: "standalone",
	allowedDevOrigins: ["13.217.5.1"],
	poweredByHeader: false,
	async headers() {
		const apiUrl = normalizeApiUrl(process.env.NEXT_PUBLIC_API_URL);
		const api = URL.canParse(apiUrl) ? new URL(apiUrl) : null;
		const connectSrc =
			api && ["http:", "https:"].includes(api.protocol)
				? `connect-src 'self' ${api.origin}`
				: "connect-src 'self'";
		const policy = [
			"default-src 'self'",
			"script-src 'self' 'unsafe-inline'",
			"style-src 'self' 'unsafe-inline'",
			connectSrc,
			"img-src 'self' data:",
			"font-src 'self'",
			"object-src 'none'",
			"base-uri 'self'",
			"frame-ancestors 'none'",
			"form-action 'self'",
		].join("; ");

		return [
			{
				source: "/:path*",
				headers: [
					{ key: "Content-Security-Policy", value: policy },
					{ key: "X-Content-Type-Options", value: "nosniff" },
					{ key: "X-Frame-Options", value: "DENY" },
					{ key: "Referrer-Policy", value: "same-origin" },
				],
			},
		];
	},
};

export default nextConfig;
