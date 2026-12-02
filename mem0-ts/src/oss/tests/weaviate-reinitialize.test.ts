/// <reference types="jest" />

jest.mock("weaviate-client", () => ({
  __esModule: true,
  default: {
    configure: {
      vectorizer: { none: () => ({ vectorizer: { name: "none" } }) },
      vectorIndex: { hnsw: () => ({ name: "hnsw", config: { type: "hnsw" } }) },
    },
  },
}));

import { WeaviateDB } from "../src/vector_stores/weaviate";

describe("WeaviateDB initialization after collection deletion", () => {
  let exists: boolean;
  let collections: {
    exists: jest.Mock;
    get: jest.Mock;
    create: jest.Mock;
    delete: jest.Mock;
  };
  let insertMany: jest.Mock;
  let store: WeaviateDB;
  const write = () =>
    store.insert(
      [[1, 0]],
      ["00000000-0000-4000-8000-000000000001"],
      [{ data: "A memory." }],
    );

  beforeEach(async () => {
    exists = true;
    insertMany = jest
      .fn()
      .mockImplementation(async (objects: Array<{ id: string }>) => {
        if (!exists) throw new Error("collection not found");
        return {
          hasErrors: false,
          errors: {},
          uuids: Object.fromEntries(
            objects.map((object, index) => [index, object.id]),
          ),
          allResponses: objects.map((object) => object.id),
          elapsedSeconds: 0,
        };
      });
    collections = {
      exists: jest.fn().mockImplementation(async () => exists),
      get: jest.fn().mockReturnValue({ data: { insertMany } }),
      create: jest.fn().mockImplementation(async () => {
        exists = true;
      }),
      delete: jest.fn().mockImplementation(async () => {
        exists = false;
      }),
    };
    store = new WeaviateDB({
      collectionName: "memories",
      embeddingModelDims: 2,
      client: { collections },
    });
    await store.initialize();
  });

  it("recreates a deleted collection before the next write", async () => {
    await store.deleteCol();
    await store.initialize();

    await expect(write()).resolves.toBeUndefined();
    expect(collections.create).toHaveBeenCalledWith(
      expect.objectContaining({ name: "memories" }),
    );
    expect(collections.exists).toHaveBeenCalledTimes(2);
  });

  it("shares the reinitialization between concurrent later writes", async () => {
    await store.deleteCol();

    await expect(Promise.all([write(), write()])).resolves.toEqual([
      undefined,
      undefined,
    ]);

    expect(collections.create).toHaveBeenCalledTimes(1);
    expect(insertMany).toHaveBeenCalledTimes(2);
  });

  it("keeps a usable collection when deletion fails", async () => {
    const error = new Error("delete failed");
    collections.delete.mockRejectedValueOnce(error);

    await expect(store.deleteCol()).rejects.toBe(error);
    await expect(write()).resolves.toBeUndefined();

    expect(collections.create).not.toHaveBeenCalled();
    expect(collections.exists).toHaveBeenCalledTimes(1);
  });

  it("retains normal initialization caching without deletion", async () => {
    await store.initialize();
    await store.initialize();
    await write();

    expect(collections.exists).toHaveBeenCalledTimes(1);
    expect(collections.create).not.toHaveBeenCalled();
  });
});
