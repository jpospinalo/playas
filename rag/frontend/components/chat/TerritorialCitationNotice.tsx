import type { SourceGroup } from "@/lib/types";
import { citedLocalScopes } from "@/lib/sourceAttribution";

interface TerritorialCitationNoticeProps {
	sources: SourceGroup[];
	citedIndices: ReadonlySet<number>;
}

export function TerritorialCitationNotice({ sources, citedIndices }: TerritorialCitationNoticeProps) {
	const scopes = citedLocalScopes(sources, citedIndices);
	if (!scopes.length) return null;

	return (
		<p className="mt-3 rounded-md border border-current/20 px-3 py-2 text-sm">
			Esta respuesta cita normas que solo rigen en: {scopes.join("; ")}
		</p>
	);
}
