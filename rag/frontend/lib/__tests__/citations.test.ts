import { beforeEach, describe, expect, it, vi } from "vitest";

const decodeCalls = vi.hoisted(() => ({ count: 0 }));

vi.mock("micromark-util-decode-string", async (importOriginal) => {
	const original = await importOriginal<typeof import("micromark-util-decode-string")>();
	return {
		decodeString: (value: string) => {
			decodeCalls.count += 1;
			return original.decodeString(value);
		},
	};
});

import { citedIndices } from "@/lib/citations";

describe("citedIndices — línea larga", () => {
	beforeEach(() => {
		decodeCalls.count = 0;
	});

	it.each([
		["sangría y tabulaciones finales", `Ejemplo &#91;doc9] y\n${" ".repeat(2048)}[doc1] fin${"\t".repeat(2048)}\nsigue`],
		["prefijo > con sangría y tabulaciones finales", `> Ejemplo &#91;doc9] y\n> ${" ".repeat(2048)}[doc1] fin${"\t".repeat(2048)}\n> sigue`],
	])("alinea en tiempo lineal con %s", (_, text) => {
		expect(citedIndices(text)).toEqual(new Set([1]));
		// Antes se probaban todas las combinaciones de prefijo y sufijo
		// (millones de decodificaciones). Ahora basta un número fijo por línea.
		expect(decodeCalls.count).toBeLessThanOrEqual(12);
	});
});
