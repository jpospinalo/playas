import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import UserConversationsPage from "@/app/admin/usuarios/[uid]/conversaciones/page";
import { listAdminConversationMessages, listAdminUserConversations } from "@/lib/api";

vi.mock("@/components/providers/AuthProvider", () => ({
	useAuth: () => ({ user: { user_id: "test-user", email: "test@example.test", display_name: null, role: "admin" } }),
}));

vi.mock("@/lib/auth", () => ({ getTokenForUser: vi.fn(() => "test-token") }));

vi.mock("next/navigation", () => ({
	useParams: () => ({ uid: "u1" }),
	useSearchParams: () => new URLSearchParams("email=usuario%40example.com"),
}));

vi.mock("@/lib/api", () => ({
	listAdminUserConversations: vi.fn(),
	listAdminConversationMessages: vi.fn(),
}));

const listConversationsMock = listAdminUserConversations as unknown as ReturnType<typeof vi.fn>;
const listMessagesMock = listAdminConversationMessages as unknown as ReturnType<typeof vi.fn>;

function page(items: unknown[], total?: number) {
	return { items, total: total ?? items.length };
}

const conversation = {
	id: "c1",
	title: "¿Puedo pescar aquí?",
	createdAt: "2026-01-01T00:00:00Z",
	updatedAt: "2026-01-02T00:00:00Z",
	messageCount: 2,
};

describe("app/admin/usuarios/[uid]/conversaciones — RF-ADM-08", () => {
	beforeEach(() => {
		listConversationsMock.mockReset();
		listMessagesMock.mockReset();
	});

	it("muestra el email del usuario en el encabezado y pide la primera página", async () => {
		listConversationsMock.mockResolvedValue(page([]));
		render(<UserConversationsPage />);
		expect(await screen.findByText("Este usuario no tiene conversaciones.")).toBeInTheDocument();
		expect(screen.getByText("usuario@example.com")).toBeInTheDocument();
		expect(listConversationsMock).toHaveBeenCalledWith(
			"u1",
			{ page: 1, pageSize: 20 },
			"test-token",
		);
	});

	it("lista todas las conversaciones, con o sin calificación, y pagina", async () => {
		listConversationsMock.mockResolvedValue(
			page(
				[
					conversation,
					{ ...conversation, id: "c2", title: null },
				],
				45,
			),
		);
		const user = userEvent.setup();
		render(<UserConversationsPage />);

		expect(await screen.findByText("¿Puedo pescar aquí?")).toBeInTheDocument();
		expect(screen.getByText("Sin título")).toBeInTheDocument();
		expect(screen.getByText("Página 1 de 3")).toBeInTheDocument();

		await user.click(screen.getByRole("button", { name: "Siguiente" }));
		expect(listConversationsMock).toHaveBeenLastCalledWith(
			"u1",
			{ page: 2, pageSize: 20 },
			"test-token",
		);
	});

	it("abrir 'Ver mensajes' muestra los mensajes en modo solo lectura, sin controles de edición", async () => {
		listConversationsMock.mockResolvedValue(page([conversation]));
		listMessagesMock.mockResolvedValue([
			{ id: "m1", role: "user", text: "¿Puedo pescar aquí?", sources: null, createdAt: "2026-01-01T00:00:00Z" },
			{
				id: "m2",
				role: "assistant",
				text: "Depende de la zona.",
				sources: [{ title: "Decreto X" }],
				createdAt: "2026-01-01T00:05:00Z",
			},
		]);
		const user = userEvent.setup();
		render(<UserConversationsPage />);

		await user.click(await screen.findByRole("button", { name: "Ver mensajes" }));
		expect(listMessagesMock).toHaveBeenCalledWith("u1", "c1", "test-token");

		const dialog = screen.getByRole("dialog");
		expect(await within(dialog).findByText("Depende de la zona.")).toBeInTheDocument();
		expect(within(dialog).getByText("Decreto X")).toBeInTheDocument();
		expect(
			within(dialog).getByText(
				"Vista de solo lectura — no se puede editar, calificar ni eliminar desde aquí.",
			),
		).toBeInTheDocument();
		expect(within(dialog).queryByRole("button", { name: /editar|calificar|eliminar/i })).toBeNull();
	});

	it("una conversación sin mensajes muestra el estado vacío del modal", async () => {
		listConversationsMock.mockResolvedValue(page([conversation]));
		listMessagesMock.mockResolvedValue([]);
		const user = userEvent.setup();
		render(<UserConversationsPage />);

		await user.click(await screen.findByRole("button", { name: "Ver mensajes" }));
		expect(
			await screen.findByText("Esta conversación no tiene mensajes."),
		).toBeInTheDocument();
	});

	it("un error al listar conversaciones se anuncia como alerta", async () => {
		listConversationsMock.mockRejectedValue(new Error("No fue posible cargar."));
		render(<UserConversationsPage />);
		expect(await screen.findByText("Error: No fue posible cargar.")).toBeInTheDocument();
		expect(screen.getByRole("alert")).toHaveTextContent("No fue posible cargar.");
	});

	it("un error al cargar los mensajes se muestra dentro del modal", async () => {
		listConversationsMock.mockResolvedValue(page([conversation]));
		listMessagesMock.mockRejectedValue(new Error("No fue posible cargar los mensajes."));
		const user = userEvent.setup();
		render(<UserConversationsPage />);

		await user.click(await screen.findByRole("button", { name: "Ver mensajes" }));
		const dialog = screen.getByRole("dialog");
		expect(
			await within(dialog).findByText("No fue posible cargar los mensajes."),
		).toBeInTheDocument();
	});
});
