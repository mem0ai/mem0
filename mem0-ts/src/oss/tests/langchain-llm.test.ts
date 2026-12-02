/// <reference types="jest" />

import { AIMessage } from "@langchain/core/messages";
import { LangchainLLM } from "../src/llms/langchain";
import {
  ADDITIVE_EXTRACTION_PROMPT,
  AdditiveExtractionSchema,
  extractJson,
} from "../src/prompts";

describe("LangchainLLM (unit)", () => {
  it("returns text from an AIMessage with no tool calls for memory extraction", async () => {
    const extraction = {
      memory: [
        { id: "0", text: "The user likes hiking.", attributed_to: "user" },
      ],
    };
    const model = {
      invoke: jest
        .fn()
        .mockResolvedValue(new AIMessage(JSON.stringify(extraction))),
    };
    const llm = new LangchainLLM({ model });

    const response = await llm.generateResponse(
      [
        { role: "system", content: ADDITIVE_EXTRACTION_PROMPT },
        { role: "user", content: "I like hiking." },
      ],
      { type: "json_object" },
    );

    expect(response).toBe(JSON.stringify(extraction));
    expect(
      AdditiveExtractionSchema.parse(
        JSON.parse(extractJson(response as string)),
      ).memory,
    ).toEqual(extraction.memory);
  });

  it("returns text when tools were supplied but the model did not call one", async () => {
    const model = {
      invoke: jest.fn().mockResolvedValue(new AIMessage("No tool needed.")),
      bindTools: jest.fn().mockReturnThis(),
    };
    const llm = new LangchainLLM({ model });

    await expect(
      llm.generateResponse([{ role: "user", content: "Hello" }], undefined, [
        { type: "function", function: { name: "lookup" } },
      ]),
    ).resolves.toBe("No tool needed.");
  });

  it("preserves real tool calls", async () => {
    const model = {
      invoke: jest.fn().mockResolvedValue(
        new AIMessage({
          content: "Looking it up.",
          tool_calls: [
            { name: "lookup", args: { topic: "hiking" }, id: "call_1" },
          ],
        }),
      ),
      bindTools: jest.fn().mockReturnThis(),
    };
    const llm = new LangchainLLM({ model });

    await expect(
      llm.generateResponse([{ role: "user", content: "Look up hiking." }]),
    ).resolves.toEqual({
      content: "Looking it up.",
      role: "assistant",
      toolCalls: [{ name: "lookup", arguments: '{"topic":"hiking"}' }],
    });
  });

  it("preserves text responses without a tool_calls property", async () => {
    const model = {
      invoke: jest.fn().mockResolvedValue({ content: "Plain text." }),
    };
    const llm = new LangchainLLM({ model });

    await expect(
      llm.generateResponse([{ role: "user", content: "Hello" }]),
    ).resolves.toBe("Plain text.");
  });

  it("preserves explicitly selected structured output", async () => {
    const extraction = { facts: ["The user likes hiking."] };
    const model = {
      invoke: jest.fn(),
      withStructuredOutput: jest.fn().mockReturnValue({
        invoke: jest.fn().mockResolvedValue(extraction),
      }),
    };
    const llm = new LangchainLLM({ model });

    await expect(
      llm.generateResponse([
        {
          role: "system",
          content:
            "Personal Information Organizer: extract relevant pieces of information",
        },
        { role: "user", content: "I like hiking." },
      ]),
    ).resolves.toBe(JSON.stringify(extraction));
  });
});
