import { decodeString } from "micromark-util-decode-string";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified } from "unified";

const parser = unified().use(remarkParse).use(remarkGfm).freeze();
type MarkdownTree = ReturnType<typeof parser.parse>;
type MarkdownNode = MarkdownTree["children"][number];

const CITATION_MARKER = /\[doc(\d+)\]/gi;

function isEscaped(text: string, index: number): boolean {
	let start = index;
	while (start > 0 && text[start - 1] === "\\") start -= 1;
	return (index - start) % 2 !== 0;
}

function markCitations(tree: MarkdownTree, markdown: string): ReadonlySet<number> {
	const indices = new Set<number>();

	function visit(children: MarkdownNode[]) {
		for (let i = children.length - 1; i >= 0; i -= 1) {
			const node = children[i];
			// Un enlace escrito por el modelo no puede originar un badge.
			if (node.type === "link" || node.type === "linkReference") continue;
			if ("children" in node) visit(node.children);
			if (node.type !== "text") continue;

			const start = node.position?.start.offset;
			const end = node.position?.end.offset;
			if (start === undefined || end === undefined) continue;
			let original = markdown.slice(start, end);
			if (original.search(CITATION_MARKER) < 0) continue;

			let decoded = original === node.value ? original : decodeString(original);
			if (decoded !== node.value) {
				// Usar la sangría normalizada solo si reconstruye todo el texto visible.
				const withoutIndent = original.replace(/\n[ \t]+/g, "\n");
				if (withoutIndent !== original && decodeString(withoutIndent) === node.value) {
					original = withoutIndent;
					decoded = node.value;
				}
			}

			const markers = [...original.matchAll(CITATION_MARKER)];
			const offsetsMatch = original === node.value;
			const canDecode = decoded === node.value;
			const visibleMarkers = canDecode ? [] : [...node.value.matchAll(CITATION_MARKER)];
			if (!canDecode && markers.length !== visibleMarkers.length) continue;

			const replacement: MarkdownNode[] = [];
			let cursor = 0;
			for (const [index, marker] of markers.entries()) {
				const number = Number(marker[1]);
				if (isEscaped(original, marker.index) || !Number.isSafeInteger(number)) continue;

				let offset = marker.index;
				if (!offsetsMatch) {
					offset = canDecode
						? decodeString(original.slice(0, offset)).length
						: visibleMarkers[index].index;
				}
				if (!node.value.startsWith(marker[0], offset)) continue;

				if (cursor < offset) {
					replacement.push({ type: "text", value: node.value.slice(cursor, offset) });
				}
				replacement.push({
					type: "link",
					url: "#docref",
					data: { hProperties: { "data-atlas-citation": number } },
					children: [{ type: "text", value: marker[0] }],
				});
				indices.add(number);
				cursor = offset + marker[0].length;
			}
			if (replacement.length === 0) continue;
			if (cursor < node.value.length) {
				replacement.push({ type: "text", value: node.value.slice(cursor) });
			}
			children.splice(i, 1, ...replacement);
		}
	}

	visit(tree.children);
	return indices;
}

export function citedIndices(markdown: string): ReadonlySet<number> {
	return markdown.search(CITATION_MARKER) < 0
		? new Set()
		: markCitations(parser.parse(markdown), markdown);
}

export function remarkCitationMarkers() {
	return (tree: MarkdownTree, file: { toString(): string }) => {
		markCitations(tree, file.toString());
	};
}
