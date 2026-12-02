/// <reference types="jest" />

import { AIMessage } from "@langchain/core/messages";
import { LangchainLLM } from "../src/llms/langchain";
import { AdditiveExtractionSchema, extractJson } from "../src/prompts";

describe("LangchainLLM content blocks", () => {
  const extraction = { memory: [{ id: "0", text: "The user likes hiking." }] };
  const json = JSON.stringify(extraction);
  const messages = [{ role: "user", content: "I like hiking." }];

  beforeEach(() => {
    jest.spyOn(console, "warn").mockImplementation(() => {});
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  it.each(["generateResponse", "generateChat"] as const)(
    "%s joins text blocks without serializing the message envelope",
    async (method) => {
      const model = {
        invoke: jest.fn().mockResolvedValue(
          new AIMessage({
            content: [
              {
                type: "image_url",
                image_url: { url: "https://example.com/a.png" },
              },
              { type: "text", text: json.slice(0, 20) },
              { type: "text", text: json.slice(20) },
            ],
          }),
        ),
      };
      const llm = new LangchainLLM({ model });

      const response = await llm[method](messages);
      const text = typeof response === "string" ? response : response.content;

      expect(text).toBe(json);
      expect(
        AdditiveExtractionSchema.parse(JSON.parse(extractJson(text))),
      ).toEqual(extraction);
    },
  );

  it("normalizes text blocks while preserving real tool calls", async () => {
    const model = {
      invoke: jest.fn().mockResolvedValue(
        new AIMessage({
          content: [
            { type: "text", text: "Looking " },
            { type: "text", text: "it up." },
          ],
          tool_calls: [
            { name: "lookup", args: { topic: "hiking" }, id: "call_1" },
          ],
        }),
      ),
    };

    await expect(
      new LangchainLLM({ model }).generateResponse(messages),
    ).resolves.toEqual({
      content: "Looking it up.",
      role: "assistant",
      toolCalls: [{ name: "lookup", arguments: '{"topic":"hiking"}' }],
    });
  });

  it("returns empty text for content blocks with no text", async () => {
    const model = {
      invoke: jest.fn().mockResolvedValue(
        new AIMessage({
          content: [
            {
              type: "image_url",
              image_url: { url: "https://example.com/a.png" },
            },
          ],
        }),
      ),
    };

    await expect(
      new LangchainLLM({ model }).generateChat(messages),
    ).resolves.toEqual({
      content: "",
      role: "assistant",
    });
  });

  it("preserves plain string content", async () => {
    const model = {
      invoke: jest.fn().mockResolvedValue(new AIMessage("Hello.")),
    };

    await expect(
      new LangchainLLM({ model }).generateChat(messages),
    ).resolves.toEqual({
      content: "Hello.",
      role: "assistant",
    });
  });
});
