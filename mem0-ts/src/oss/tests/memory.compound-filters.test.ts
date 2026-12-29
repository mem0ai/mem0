import fs from "fs";
import os from "os";
import path from "path";

import { MemoryVectorStore } from "../src/vector_stores/memory";

describe("MemoryVectorStore compound field filters", () => {
  let tmpDir: string;
  let store: MemoryVectorStore;

  beforeEach(async () => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "mem0-memory-store-"));
    store = new MemoryVectorStore({
      dimension: 2,
      dbPath: path.join(tmpDir, "vectors.db"),
    });
    await store.insert(
      [
        [1, 0],
        [0, 1],
        [1, 1],
      ],
      ["young", "middle", "old"],
      [
        { data: "young", user_id: "u1", age: 5 },
        { data: "middle", user_id: "u1", age: 15 },
        { data: "old", user_id: "u1", age: 25 },
      ],
    );
  });

  afterEach(() => {
    store.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  test("applies every operator in a compound range condition via list()", async () => {
    const [results, count] = await store.list({
      user_id: "u1",
      age: { gte: 10, lte: 20 },
    });

    expect(count).toBe(1);
    expect(results.map((result) => result.id)).toEqual(["middle"]);
  });

  test("applies compound operators regardless of key order", async () => {
    const [results, count] = await store.list({
      user_id: "u1",
      age: { lte: 20, gte: 10 },
    });

    expect(count).toBe(1);
    expect(results.map((result) => result.id)).toEqual(["middle"]);
  });

  test("applies compound operators via search()", async () => {
    const results = await store.search([1, 0], 10, {
      user_id: "u1",
      age: { gte: 10, lte: 20 },
    });

    expect(results.map((result) => result.id)).toEqual(["middle"]);
  });

  test("ANDs in and nin when combined on the same field", async () => {
    const [results, count] = await store.list({
      user_id: "u1",
      age: { in: [5, 15], nin: [5] },
    });

    expect(count).toBe(1);
    expect(results.map((result) => result.id)).toEqual(["middle"]);
  });
});
