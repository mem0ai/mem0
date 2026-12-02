/// <reference types="jest" />

const mockFetch = jest.fn();
let data: Array<{ object: string; index: number; embedding: number[] }>;
let status: number;
let requestBody: Record<string, any>;

jest.mock("openai", () => {
  const sdk = jest.requireActual("openai");
  const OpenAI = sdk.default || sdk.OpenAI;
  return {
    ...sdk,
    __esModule: true,
    default: jest
      .fn()
      .mockImplementation(
        (config) => new OpenAI({ ...config, fetch: mockFetch, maxRetries: 0 }),
      ),
  };
});

import { LMStudioEmbedder } from "../src/embeddings/lmstudio";

describe("LMStudioEmbedder batch response alignment", () => {
  beforeEach(() => {
    status = 200;
    data = [];
    mockFetch.mockReset();
    mockFetch.mockImplementation(async (input: RequestInfo | URL, init) => {
      requestBody = await new Request(input, init).json();
      return Response.json(
        status === 200
          ? {
              object: "list",
              model: "test-model",
              data,
              usage: { prompt_tokens: 2, total_tokens: 2 },
            }
          : {
              error: {
                message: "invalid request",
                type: "invalid_request_error",
              },
            },
        { status },
      );
    });
  });

  it.each([0, 1, 3])(
    "rejects %s returned embeddings for two texts",
    async (count) => {
      data = Array.from({ length: count }, (_, index) => ({
        object: "embedding",
        index,
        embedding: [index, 1],
      }));
      const embedder = new LMStudioEmbedder({ model: "test-model" });

      await expect(embedder.embedBatch(["first", "second"])).rejects.toThrow(
        new RegExp(`returned ${count} embeddings for 2 texts`),
      );
    },
  );

  it("preserves response-index ordering and input normalization", async () => {
    data = [
      { object: "embedding", index: 1, embedding: [0, 1] },
      { object: "embedding", index: 0, embedding: [1, 0] },
    ];

    await expect(
      new LMStudioEmbedder({ model: "test-model" }).embedBatch([
        "first\nline",
        "second",
      ]),
    ).resolves.toEqual([
      [1, 0],
      [0, 1],
    ]);
    expect(requestBody.input).toEqual(["first line", "second"]);
  });

  it("preserves API error wrapping", async () => {
    status = 400;

    await expect(
      new LMStudioEmbedder({ model: "test-model" }).embedBatch([
        "first",
        "second",
      ]),
    ).rejects.toThrow(/LM Studio embedder failed: 400/);
  });
});
