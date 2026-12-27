import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AssistantBubble } from "@/components/chat/AssistantBubble";
import { SourcesAccordion } from "@/components/chat/SourcesAccordion";
import { normalizeSources, type SourceGroup } from "@/lib/types";

const historicalMark = "Texto histórico · Sustituido desde 2023-11-22";

const normativeSources: SourceGroup[] = [
	{
		source: "decreto.pdf",
		title: "Decreto de prueba",
		doc_type: "normativa",
		metadata: { doc_type: "normativa", norma: "Decreto de prueba" },
		fragments: [
			{
				index: 4,
				content: "Cuerpo del artículo siete.\nÚltima línea íntegra del pasaje.",
				metadata: {
					titulo: "Título primero",
					capitulo: "Capítulo dos",
					articulo: "7",
					vigencia_cita: historicalMark,
					section_name: "Objeto",
					summary: "Resumen descriptivo separado.",
				},
			},
			{
				index: 9,
				content: "Cuerpo del artículo setenta y dos.",
				metadata: {
					titulo: "Título segundo",
					capitulo: "Capítulo seis",
					articulo: "72",
				},
			},
		],
	},
];

function renderAnswer(sources = normativeSources, text = "Primero [doc4]; segundo [doc9].") {
	return render(
		<AssistantBubble
			text={text}
			sources={sources}
			messageId="answer-1"
			isRated={false}
			onRate={vi.fn().mockResolvedValue(undefined)}
		/>,
	);
}

describe("Atribución de los pasajes citados", () => {
	it.each(["doc", "Doc", "DOC"])(
		"enlaza [%s4] al índice global y mantiene deshabilitada la fuente ausente",
		async (marker) => {
			const user = userEvent.setup();
			renderAnswer(normativeSources, `Respuesta [${marker}4], referencia ausente [${marker}99].`);
			await user.click(screen.getByRole("button", { name: "Ver fuente 4" }));
			expect(screen.getByRole("region", { name: "Fuente 4: Decreto de prueba" })).toHaveTextContent(
				"Última línea íntegra del pasaje.",
			);
			expect(screen.getByRole("button", { name: "Fuente 99 no disponible" })).toBeDisabled();
			expect(screen.queryByRole("button", { name: "Ver fuente 1" })).not.toBeInTheDocument();
		},
	);

	it("cambia artículo, capítulo y título con la cita activa del mismo archivo", async () => {
		const user = userEvent.setup();
		renderAnswer();
		await user.click(screen.getByRole("button", { name: "Ver fuente 9" }));
		const second = within(screen.getByRole("region", { name: "Fuente 9: Decreto de prueba" }));
		expect(second.getByText("72")).toBeInTheDocument();
		expect(second.getByText("Capítulo seis")).toBeInTheDocument();
		expect(second.getByText("Título segundo").closest("dl")).toHaveClass(
			"doc-popover-meta--normative",
		);
		expect(second.queryByText("7")).not.toBeInTheDocument();
		expect(second.queryByText(historicalMark)).not.toBeInTheDocument();
		await user.click(screen.getByRole("button", { name: "Ver fuente 4" }));
		const first = within(screen.getByRole("region", { name: "Fuente 4: Decreto de prueba" }));
		expect(first.getByText("7")).toBeInTheDocument();
		expect(first.getByText("Capítulo dos")).toBeInTheDocument();
		expect(first.getByText(historicalMark)).toBeInTheDocument();
		expect(first.queryByText("72")).not.toBeInTheDocument();
	});

	it("muestra la vigencia de jurisprudencia solo en el fragmento que la declara", async () => {
		const user = userEvent.setup();
		renderAnswer([{
			source: "palencia.pdf",
			title: "Sentencia de prueba",
			doc_type: "jurisprudencia",
			metadata: {
				doc_type: "jurisprudencia",
				Corporación: "Consejo de Estado",
				vigencia_cita: "Aviso de grupo que no corresponde a los pasajes",
			},
			fragments: [
				{ index: 4, content: "Pasaje con vigencia.", metadata: { vigencia_cita: historicalMark } },
				{ index: 9, content: "Pasaje sin vigencia.", metadata: {} },
			],
		}]);

		await user.click(screen.getByRole("button", { name: "Ver fuente 4" }));
		const firstCitation = within(screen.getByRole("region", { name: "Fuente 4: Sentencia de prueba" }));
		expect(firstCitation.getByText("Vigencia")).toBeInTheDocument();
		expect(firstCitation.getByText(historicalMark)).toHaveClass("citation-temporal-value");
		await user.click(screen.getByRole("button", { name: "Ver fuente 9" }));
		const secondCitation = within(screen.getByRole("region", { name: "Fuente 9: Sentencia de prueba" }));
		expect(secondCitation.queryByText("Vigencia")).not.toBeInTheDocument();

		await user.click(screen.getByRole("button", { name: "2 fragmentos citados" }));
		const first = screen.getByText("Pasaje con vigencia.", { selector: ".line-clamp-3" }).closest("li")!;
		const second = screen.getByText("Pasaje sin vigencia.", { selector: ".line-clamp-3" }).closest("li")!;
		expect(within(first).getByText(historicalMark)).toHaveClass("citation-temporal-value");
		expect(within(second).queryByText("Vigencia:")).not.toBeInTheDocument();
		expect(screen.queryByText("Aviso de grupo que no corresponde a los pasajes")).not.toBeInTheDocument();
	});

	it("el acordeón atribuye cada artículo a su propio fragmento", async () => {
		const user = userEvent.setup();
		render(<SourcesAccordion sources={normativeSources} />);
		await user.click(screen.getByRole("button", { name: "2 fragmentos consultados" }));
		const first = screen.getByText(/Cuerpo del artículo siete/).closest("li")!;
		const second = screen.getByText("Cuerpo del artículo setenta y dos.").closest("li")!;
		expect(within(first).getByText("7")).toBeInTheDocument();
		expect(within(first).queryByText("72")).not.toBeInTheDocument();
		expect(within(first).getByText(historicalMark)).toBeInTheDocument();
		expect(within(second).queryByText(historicalMark)).not.toBeInTheDocument();
		expect(within(second).getByText("72")).toBeInTheDocument();
		expect(within(second).queryByText("7")).not.toBeInTheDocument();
	});

	it("conserva el fallback de metadata de grupo en fuentes históricas sin jerarquía de fragmento", async () => {
		const user = userEvent.setup();
		const historical: SourceGroup[] = [{
			...normativeSources[0],
			metadata: { doc_type: "normativa", articulo: "8 histórico", capitulo: "Capítulo histórico" },
			fragments: [{ index: 4, content: "Pasaje histórico.", metadata: {} }],
		}];
		renderAnswer(historical, "Respuesta [doc4].");
		await user.click(screen.getByRole("button", { name: "Ver fuente 4" }));
		expect(within(screen.getByRole("region")).getByText("8 histórico")).toBeInTheDocument();
		await user.click(screen.getByRole("button", { name: "1 fragmento citado" }));
		const fragment = screen.getByText("Pasaje histórico.", { selector: ".line-clamp-3" }).closest("li")!;
		expect(within(fragment).getByText("Capítulo histórico")).toBeInTheDocument();
	});

	it("no presta al fragmento parcialmente descrito un artículo heredado del grupo", async () => {
		const user = userEvent.setup();
		const partial: SourceGroup[] = [{
			...normativeSources[0],
			metadata: { doc_type: "normativa", articulo: "777 ajeno" },
			fragments: [{ index: 4, content: "Pasaje sin artículo identificado.", metadata: { capitulo: "Capítulo propio" } }],
		}];
		renderAnswer(partial, "Respuesta [doc4].");
		await user.click(screen.getByRole("button", { name: "Ver fuente 4" }));
		expect(within(screen.getByRole("region")).getByText("Capítulo propio")).toBeInTheDocument();
		expect(screen.queryByText("777 ajeno")).not.toBeInTheDocument();
	});

	it("la recarga SQL conserva los índices y la jerarquía sin mutar las fuentes", async () => {
		const user = userEvent.setup();
		const stored = JSON.stringify(normativeSources);
		const reloaded = normalizeSources(JSON.parse(stored));
		renderAnswer(reloaded, "Pasaje recuperado [doc9].");
		await user.click(screen.getByRole("button", { name: "1 fragmento citado · 1 solo consultado" }));
		const consulted = screen.getByText("Solo consultados (1)").closest("details");
		expect(consulted).toHaveTextContent("Cuerpo del artículo siete.");
		expect(consulted).not.toHaveTextContent("Cuerpo del artículo setenta y dos.");
		expect(consulted).not.toHaveAttribute("open");
		await user.click(screen.getByRole("button", { name: "Ver fuente 9" }));
		expect(within(screen.getByRole("region")).getByText("72")).toBeInTheDocument();
		expect(JSON.stringify(reloaded)).toBe(stored);
	});

	it("separa dos pasajes del mismo archivo según las citas disponibles que renderiza Markdown", async () => {
		const user = userEvent.setup();
		renderAnswer(
			normativeSources,
			"Evidencia [Doc04] y repetida [doc4]. Código `[doc9]`. [Nota](#docref-9). Ausente [doc99].",
		);
		const accordion = screen.getByRole("button", { name: "1 fragmento citado · 1 solo consultado" });
		const content = document.getElementById(accordion.getAttribute("aria-controls") ?? "");
		expect(content).toHaveAttribute("inert");
		expect(screen.getAllByRole("button", { name: "Ver fuente 4" })).toHaveLength(2);
		expect(screen.queryByRole("button", { name: "Ver fuente 9" })).not.toBeInTheDocument();
		expect(screen.getByRole("button", { name: "Fuente 99 no disponible" })).toBeDisabled();

		await user.click(accordion);
		expect(content).not.toHaveAttribute("inert");
		const cited = screen.getByText(/Cuerpo del artículo siete/).closest("li")!;
		expect(cited.closest("details")).toBeNull();
		expect(within(cited).getByText("4")).toBeInTheDocument();
		const summary = screen.getByText("Solo consultados (1)");
		const details = summary.closest("details")!;
		expect(details).not.toHaveAttribute("open");
		await user.click(summary);
		expect(details).toHaveAttribute("open");
		const consulted = within(details).getByText("Cuerpo del artículo setenta y dos.").closest("li")!;
		expect(within(consulted).getByText("9")).toBeInTheDocument();
		expect(within(consulted).getByText("72")).toBeInTheDocument();
	});

	it("clasifica al llegar las fuentes después del texto del asistente", () => {
		const text = "Pasaje [doc9].";
		const { rerender } = renderAnswer([], text);
		expect(screen.getByRole("button", { name: "Fuente 9 no disponible" })).toBeDisabled();
		expect(screen.queryByRole("button", { name: /fragmento citado/ })).not.toBeInTheDocument();

		rerender(
			<AssistantBubble
				text={text}
				sources={normativeSources}
				messageId="answer-1"
				isRated={false}
				onRate={vi.fn().mockResolvedValue(undefined)}
			/>,
		);
		expect(screen.getByRole("button", { name: "Ver fuente 9" })).toBeEnabled();
		expect(screen.getByRole("button", { name: "1 fragmento citado · 1 solo consultado" })).toBeInTheDocument();
	});

	it("el resumen no reemplaza el cuerpo completo y se conserva el texto Markdown", async () => {
		const user = userEvent.setup();
		const { container } = renderAnswer(normativeSources, "**Respuesta** [doc4]. [Sitio](https://example.org/ayuda)");
		expect(screen.getByText("Sitio").closest("a")).toBeNull();
		expect(container.querySelector("strong")).toHaveTextContent("Respuesta");
		await user.click(screen.getByRole("button", { name: "Ver fuente 4" }));
		expect(container.querySelector(".doc-popover-content--scroll")?.textContent).toBe(normativeSources[0].fragments[0].content);
		expect(container.querySelector(".doc-popover-summary")).toHaveTextContent("Resumen descriptivo separado.");
	});

	it("las fuentes planas antiguas normalizadas conservan atribución y cuerpo", async () => {
		const user = userEvent.setup();
		const legacy = normalizeSources([{ source: "anterior.pdf", title: "Norma anterior", content: "Cuerpo legado.", metadata: { doc_type: "normativa", articulo: "5 legado" } }]);
		renderAnswer(legacy, "Respuesta [DOC1].");
		await user.click(screen.getByRole("button", { name: "Ver fuente 1" }));
		const popover = within(screen.getByRole("region"));
		expect(popover.getByText("5 legado")).toBeInTheDocument();
		expect(popover.getByText("Cuerpo legado.")).toBeInTheDocument();
	});
});

describe("Ámbito territorial de las fuentes", () => {
	const sources = structuredClone(normativeSources);
	Object.assign(sources[0].fragments[0].metadata, {
		ambito_territorial: "Turbo, Antioquia",
		ambito_territorial_local: true,
	});
	Object.assign(sources[0].fragments[1].metadata, {
		ambito_territorial: "Colombia (nacional)",
		ambito_territorial_local: false,
	});

	it("muestra el ámbito de la fuente y avisa por el índice local citado", async () => {
		renderAnswer(sources);
		expect(screen.getByText("Esta respuesta cita normas que solo rigen en: Turbo, Antioquia (fuente 4)"))
			.toBeInTheDocument();
		await userEvent.click(screen.getByRole("button", { name: "Ver fuente 4" }));
		const source = within(screen.getByRole("region", { name: "Fuente 4: Decreto de prueba" }));
		expect(source.getByText("Ámbito")).toBeInTheDocument();
		expect(source.getByText("Turbo, Antioquia")).toBeInTheDocument();
	});

	it("muestra el nombre corto junto al índice de la cita local", () => {
		renderAnswer(sources, "Respuesta local [doc4].");
		const badge = screen.getByRole("button", { name: "Ver fuente 4" });
		expect(badge.textContent).toBe("4 · Turbo");
		expect(badge).toHaveAccessibleDescription("Turbo");
	});

	it("nombra San Andrés y Providencia en las citas del departamento archipiélago", () => {
		const groups = structuredClone(sources);
		for (const group of groups) {
			for (const fragment of group.fragments) {
				if (fragment.index === 4) {
					fragment.metadata.ambito_territorial =
						"Departamento Archipiélago de San Andrés, Providencia y Santa Catalina (UAC Caribe Insular)";
				}
			}
		}
		renderAnswer(groups, "Respuesta local [doc4].");
		expect(screen.getByRole("button", { name: "Ver fuente 4" }).textContent)
			.toBe("4 · San Andrés y Providencia");
	});

	it("mantiene solo el número en la cita de una norma nacional", () => {
		renderAnswer(sources, "Respuesta nacional [doc9].");
		expect(screen.getByRole("button", { name: "Ver fuente 9" }).textContent).toBe("9");
	});

	it("muestra el ámbito por separado cuando hay varias citas juntas", () => {
		const groups = structuredClone(sources);
		groups.push({
			source: "fallo.pdf",
			title: "Sentencia de prueba",
			doc_type: "jurisprudencia",
			metadata: {},
			fragments: [{ index: 6, content: "Cuerpo de la sentencia.", metadata: {} }],
		});
		renderAnswer(groups, "Respuesta con tres fuentes [doc4][doc9][doc6].");
		expect(Array.from(document.querySelectorAll("[data-doc-badge]"), badge => badge.textContent))
			.toEqual(["4 · Turbo", "9", "6"]);
	});

	it("omite el aviso si la norma local fue consultada pero no citada", () => {
		renderAnswer(sources, "Respuesta nacional [doc9], con fuente ausente [doc99].");
		expect(screen.queryByText(/Esta respuesta cita normas que solo rigen en/)).not.toBeInTheDocument();
	});
});
