/// <reference types="jest" />

const mockRequestBodies: Record<string, any>[] = [];
const mockFetch = jest.fn();

jest.mock("@mistralai/mistralai", () => {
  const sdk = jest.requireActual("@mistralai/mistralai");
  return {
    ...sdk,
    Mistral: jest.fn().mockImplementation((config) => {
      return new sdk.Mistral({
        ...config,
        httpClient: new sdk.HTTPClient({ fetcher: mockFetch }),
      });
    }),
  };
});

import { MistralLLM } from "../src/llms/mistral";

describe("MistralLLM response format", () => {
  beforeEach(() => {
    mockRequestBodies.length = 0;
    mockFetch.mockReset();
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init) => {
      const request = new Request(input, init);
      mockRequestBodies.push(await request.json());
      return new Response(
        JSON.stringify({
          id: "test-completion",
          object: "chat.completion",
          created: 0,
          model: "test-model",
          choices: [
            {
              index: 0,
              message: { role: "assistant", content: '{"memory":[]}' },
              finish_reason: "stop",
            },
          ],
          usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
  });

  it.each(["json_object", "text"])(
    "serializes the requested %s format in the actual SDK HTTP body",
    async (type) => {
      const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });

      await expect(
        llm.generateResponse([{ role: "user", content: "Return JSON." }], {
          type,
        }),
      ).resolves.toBe('{"memory":[]}');

      expect(mockRequestBodies).toEqual([
        expect.objectContaining({
          model: "test-model",
          messages: [{ role: "user", content: "Return JSON." }],
          response_format: { type },
        }),
      ]);
    },
  );

  it("omits response_format when no format was requested", async () => {
    const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });

    await llm.generateResponse([{ role: "user", content: "Hello." }]);

    expect(mockRequestBodies).toHaveLength(1);
    expect(mockRequestBodies[0]).not.toHaveProperty("response_format");
  });

  it("preserves tool definitions while requesting JSON output", async () => {
    const llm = new MistralLLM({ apiKey: "test-key", model: "test-model" });
    const tools = [
      {
        type: "function",
        function: {
          name: "lookup",
          parameters: { type: "object", properties: {} },
        },
      },
    ];

    await llm.generateResponse(
      [{ role: "user", content: "Return JSON." }],
      { type: "json_object" },
      tools,
    );

    expect(mockRequestBodies[0].tools).toEqual(tools);
    expect(mockRequestBodies[0].response_format).toEqual({
      type: "json_object",
    });
  });
});
