/// <reference types="jest" />

const mockFetch = jest.fn();
let mockMessage: Record<string, any>;
jest.mock("@mistralai/mistralai", () => {
  const sdk = jest.requireActual("@mistralai/mistralai");
  return {
    ...sdk,
    Mistral: jest.fn().mockImplementation(
      (config) =>
        new sdk.Mistral({
          ...config,
          httpClient: new sdk.HTTPClient({ fetcher: mockFetch }),
        }),
    ),
  };
});

import { MistralLLM } from "../src/llms/mistral";
import { AdditiveExtractionSchema, extractJson } from "../src/prompts";

describe("MistralLLM content blocks", () => {
  const extraction = { memory: [{ id: "0", text: "The user likes hiking." }] };
  const json = JSON.stringify(extraction);
  const thinking = {
    type: "thinking",
    thinking: [{ type: "text", text: "Reasoning." }],
  };
  const messages = [{ role: "user", content: "I like hiking." }];

  beforeEach(() => {
    mockMessage = {
      role: "assistant",
      content: [
        thinking,
        { type: "text", text: json.slice(0, 20) },
        { type: "text", text: json.slice(20) },
      ],
    };
    mockFetch.mockReset();
    mockFetch.mockImplementation(
      async () =>
        new Response(
          JSON.stringify({
            id: "test-completion",
            object: "chat.completion",
            created: 0,
            model: "test-model",
            choices: [
              { index: 0, message: mockMessage, finish_reason: "stop" },
            ],
            usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
    );
  });

  it.each(["generateResponse", "generateChat"] as const)(
    "%s excludes thinking blocks and preserves final JSON text",
    async (method) => {
      const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });
      const response = await llm[method](messages);
      const text = typeof response === "string" ? response : response.content;

      expect(text).toBe(json);
      expect(
        AdditiveExtractionSchema.parse(JSON.parse(extractJson(text))),
      ).toEqual(extraction);
    },
  );

  it("preserves tool calls while excluding thinking content", async () => {
    mockMessage.content = [thinking, { type: "text", text: "Looking it up." }];
    mockMessage.tool_calls = [
      {
        id: "call_1",
        type: "function",
        function: { name: "lookup", arguments: '{"topic":"hiking"}' },
      },
    ];
    const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });

    await expect(llm.generateResponse(messages)).resolves.toEqual({
      content: "Looking it up.",
      role: "assistant",
      toolCalls: [{ name: "lookup", arguments: '{"topic":"hiking"}' }],
    });
  });

  it("returns empty text when there is only a thinking block", async () => {
    mockMessage.content = [thinking];
    const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });

    await expect(llm.generateResponse(messages)).resolves.toBe("");
  });

  it.each([
    { content: "Plain text." },
    {
      content: [
        { type: "text", text: "Plain " },
        { type: "text", text: "text." },
      ],
    },
  ])("preserves text-only content $content", async ({ content }) => {
    mockMessage.content = content;
    const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });

    await expect(llm.generateResponse(messages)).resolves.toBe("Plain text.");
  });
});
