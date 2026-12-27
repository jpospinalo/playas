import type { SourceGroup, SourceMetadata } from "@/lib/types";

const NORMATIVE_LABELS = [
	["titulo", "Título"],
	["capitulo", "Capítulo"],
	["articulo", "Artículo"],
] as const;

export function vigenciaAttribution(fragment: SourceMetadata): Array<{ label: string; value: string }> {
	const value = fragment.vigencia_cita;
	return typeof value === "string" && value.trim() ? [{ label: "Vigencia", value }] : [];
}

/** Hierarchy belongs to the cited fragment, not to every article in its file. */
export function normativeAttribution(
	fragment: SourceMetadata,
	legacyGroup: SourceMetadata,
): Array<{ label: string; value: string }> {
	// Older saved groups can carry the hierarchy only at document level.
	// Do not merge those fields into a partially described current fragment.
	const metadata = NORMATIVE_LABELS.some(
		([key]) => typeof fragment[key] === "string" && fragment[key].trim(),
	)
		? fragment
		: legacyGroup;
	const rows: Array<{ label: string; value: string }> = NORMATIVE_LABELS.flatMap(([key, label]) => {
		const value = metadata[key];
		return typeof value === "string" && value ? [{ label, value }] : [];
	});
	const scope = fragment.ambito_territorial;
	if (typeof scope === "string" && scope.trim()) {
		rows.push({ label: "Ámbito", value: scope });
	}
	return [...rows, ...vigenciaAttribution(fragment)];
}

export function shortTerritorialScope(fragment: SourceMetadata): string | undefined {
	const scope = fragment.ambito_territorial;
	if (fragment.ambito_territorial_local !== true || typeof scope !== "string") {
		return undefined;
	}
	if (scope.startsWith("Departamento Archipiélago de San Andrés")) return "San Andrés y Providencia";
	return scope.split(/[,()]/, 1)[0]?.trim() || undefined;
}

export function citedLocalScopes(sources: SourceGroup[], indices: ReadonlySet<number>): string[] {
	const scopes = new Map<string, number[]>();
	for (const group of sources) {
		for (const { index, metadata } of group.fragments) {
			const scope = metadata.ambito_territorial;
			if (!indices.has(index) || metadata.ambito_territorial_local !== true ||
				typeof scope !== "string" || !scope.trim()) {
				continue;
			}
			const existing = scopes.get(scope) ?? [];
			if (!existing.includes(index)) existing.push(index);
			scopes.set(scope, existing);
		}
	}
	return [...scopes].map(([scope, references]) => {
		const label = references.length === 1 ? "fuente" : "fuentes";
		return `${scope} (${label} ${references.sort((a, b) => a - b).join(", ")})`;
	});
}
