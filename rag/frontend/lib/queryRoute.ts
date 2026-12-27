import type { QueryRoute } from "@/lib/types";

export function queryRouteLabel(route?: QueryRoute): string | undefined {
	if (route === "out_of_scope") return "Fuera del alcance de ATLAS";
	if (route === "needs_clarification") return "ATLAS necesita una aclaración";
}
