/// <reference types="jest" />

import type { WeaviateClient } from "weaviate-client";
import { WeaviateDB } from "../src/vector_stores/weaviate";

jest.mock("weaviate-client", () => ({ __esModule: true, default: {} }));

type Collection = ReturnType<WeaviateClient["collections"]["get"]>;
type InsertManyResult = Awaited<ReturnType<Collection["data"]["insertMany"]>>;

describe("WeaviateDB batch insert results", () => {
  const ids = [
    "00000000-0000-4000-8000-000000000001",
    "00000000-0000-4000-8000-000000000002",
  ];
  const vectors = [
    [1, 0],
    [0, 1],
  ];
  const payloads = [{ data: "First memory." }, { data: "Second memory." }];
  let insertMany: jest.Mock;
  let store: WeaviateDB;

  beforeEach(async () => {
    insertMany = jest.fn();
    store = new WeaviateDB({
      collectionName: "memories",
      embeddingModelDims: 2,
      client: {
        collections: {
          exists: jest.fn().mockResolvedValue(true),
          get: jest.fn().mockReturnValue({ data: { insertMany } }),
        },
      },
    });
    await store.initialize();
  });

  it.each([1, 2])(
    "rejects when %s objects have SDK-reported errors",
    async (count) => {
      const errors = ids.map((id, index) => ({
        message: "vector dimension mismatch",
        object: { collection: "memories", id, properties: payloads[index] },
      }));
      const result: InsertManyResult = {
        allResponses: count === 1 ? [ids[0], errors[1]] : errors,
        elapsedSeconds: 0.01,
        errors: count === 1 ? { 1: errors[1] } : { 0: errors[0], 1: errors[1] },
        hasErrors: true,
        uuids: count === 1 ? { 0: ids[0] } : {},
      };
      insertMany.mockResolvedValue(result);

      await expect(store.insert(vectors, ids, payloads)).rejects.toThrow(
        /Weaviate.*batch/i,
      );
    },
  );

  it("preserves successful batch writes and object order", async () => {
    const result: InsertManyResult = {
      allResponses: ids,
      elapsedSeconds: 0.01,
      errors: {},
      hasErrors: false,
      uuids: { 0: ids[0], 1: ids[1] },
    };
    insertMany.mockResolvedValue(result);

    await expect(store.insert(vectors, ids, payloads)).resolves.toBeUndefined();
    expect(insertMany).toHaveBeenCalledWith([
      { id: ids[0], properties: payloads[0], vectors: vectors[0] },
      { id: ids[1], properties: payloads[1], vectors: vectors[1] },
    ]);
  });

  it("preserves a rejected SDK request error", async () => {
    const error = new Error("connection unavailable");
    insertMany.mockRejectedValue(error);

    await expect(store.insert(vectors, ids, payloads)).rejects.toBe(error);
  });
});
