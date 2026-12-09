/**
 * Utility commands: status, import.
 */

import fs from "node:fs";
import boxen from "boxen";
import type { Backend } from "../backend/base.js";
import { colors, printError, printSuccess, timedStatus } from "../branding.js";
import { formatAgentEnvelope } from "../output.js";
import { setCurrentCommand } from "../state.js";

const { brand, dim, success, error: errorColor } = colors;

export async function cmdStatus(
	backend: Backend,
	opts: { userId?: string; agentId?: string; output?: string } = {},
): Promise<void> {
	setCurrentCommand("status");
	const start = performance.now();
	let result: Record<string, unknown>;
	try {
		result = await timedStatus("Checking connection...", async () => {
			return backend.status({ userId: opts.userId, agentId: opts.agentId });
		});
	} catch (e) {
		result = {
			connected: false,
			error: e instanceof Error ? e.message : String(e),
		};
	}
	const elapsed = (performance.now() - start) / 1000;

	if (opts.output === "agent" || opts.output === "json") {
		formatAgentEnvelope({
			command: "status",
			data: {
				connected: result.connected,
				backend: result.backend ?? null,
				base_url: result.base_url ?? null,
			},
			durationMs: Math.round(elapsed * 1000),
		});
		return;
	}

	const lines: string[] = [];
	if (result.connected) {
		lines.push(`  ${success("\u25cf")} Connected`);
	} else {
		lines.push(`  ${errorColor("\u25cf")} Disconnected`);
	}

	lines.push(`  ${dim("Backend:")}  ${result.backend ?? "?"}`);
	if (result.base_url) {
		lines.push(`  ${dim("API URL:")}  ${result.base_url}`);
	}
	if (result.error) {
		lines.push(`  ${errorColor("Error:")}    ${result.error}`);
		if (String(result.error).includes("Authentication failed")) {
			lines.push("");
			lines.push(
				`  ${dim("Run")} ${brand("mem0 init")} ${dim("to reconfigure your API key")}`,
			);
			lines.push(
				`  ${dim("Get a key at")} ${brand("https://app.mem0.ai/dashboard/api-keys?utm_source=oss&utm_medium=cli-node")}`,
			);
		}
	}
	lines.push(`  ${dim("Latency:")}  ${elapsed.toFixed(2)}s`);

	const content = lines.join("\n");
	console.log();
	console.log(
		boxen(content, {
			title: brand("Connection Status"),
			titleAlignment: "left",
			borderColor: "magenta",
			padding: 1,
		}),
	);
	console.log();
}

export async function cmdImport(
	backend: Backend,
	filePath: string,
	opts: { userId?: string; agentId?: string; output?: string },
): Promise<void> {
	setCurrentCommand("import");
	const structuredOutput = opts.output === "agent" || opts.output === "json";
	let data: (Record<string, unknown> | null)[];
	try {
		const raw = fs.readFileSync(filePath, "utf-8");
		const parsed = JSON.parse(raw);
		data = Array.isArray(parsed) ? parsed : [parsed];
	} catch (e) {
		const error = `Failed to read file: ${e instanceof Error ? e.message : e}`;
		if (structuredOutput) {
			formatAgentEnvelope({ command: "import", data: null, error });
		} else {
			printError(error);
		}
		process.exitCode = 1;
		return;
	}

	let added = 0;
	const errors: { item: number; error: string }[] = [];
	const start = performance.now();

	for (let i = 0; i < data.length; i++) {
		const item = data[i];
		try {
			const content = item?.memory ?? item?.text ?? item?.content;
			if (!item || typeof content !== "string" || !content) {
				throw new Error("Expected non-empty text in memory, text, or content.");
			}
			await backend.add(content, undefined, {
				userId: opts.userId ?? (item.user_id as string | undefined),
				agentId: opts.agentId ?? (item.agent_id as string | undefined),
				metadata: item.metadata as Record<string, unknown> | undefined,
			});
			added++;
		} catch (e) {
			errors.push({
				item: i + 1,
				error: e instanceof Error ? e.message : String(e),
			});
		}

		if (!structuredOutput && ((i + 1) % 10 === 0 || i === data.length - 1)) {
			process.stdout.write(
				`\r  ${dim(`Importing memories... ${i + 1}/${data.length}`)}`,
			);
		}
	}

	const elapsed = (performance.now() - start) / 1000;
	const failed = errors.length;
	const error =
		failed > 0
			? `Failed to import ${failed} of ${data.length} memories.`
			: undefined;
	if (error) process.exitCode = 1;

	if (structuredOutput) {
		formatAgentEnvelope({
			command: "import",
			data: { added, failed, errors: error ? errors : undefined },
			error,
			durationMs: Math.round(elapsed * 1000),
		});
		return;
	}

	console.log(); // Clear progress line
	if (error) {
		for (const failure of errors) {
			printError(`Item ${failure.item}: ${failure.error}`);
		}
		printError(`${error} Imported ${added} memories.`);
	} else {
		printSuccess(`Imported ${added} memories (${elapsed.toFixed(2)}s)`);
	}
}
