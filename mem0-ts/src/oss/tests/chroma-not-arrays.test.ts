/// <reference types="jest" />

import { ChromaDB } from "../src/vector_stores/chroma";

const records = [
  { id: "blocked", status: "blocked", category: "x" },
  { id: "closed", status: "closed", category: "x" },
  { id: "open", status: "open", category: "x" },
  { id: "other-category", status: "blocked", category: "y" },
];

function matchesWhere(
  record: Record<string, any>,
  where: Record<string, any>,
): boolean {
  if (where.$and)
    return where.$and.every((part: any) => matchesWhere(record, part));
  if (where.$or)
    return where.$or.some((part: any) => matchesWhere(record, part));
  return Object.entries(where).every(([key, condition]) => {
    if (condition.$in) return condition.$in.includes(record[key]);
    if (condition.$nin) return !condition.$nin.includes(record[key]);
    if (Object.prototype.hasOwnProperty.call(condition, "$ne"))
      return record[key] !== condition.$ne;
    return record[key] === condition.$eq;
  });
}

describe("ChromaDB negated array filters", () => {
  let store: ChromaDB;
  let get: jest.Mock;

  beforeEach(async () => {
    get = jest.fn().mockImplementation(({ where }) => {
      const matches = records.filter((record) => matchesWhere(record, where));
      return Promise.resolve({
        ids: matches.map((record) => record.id),
        metadatas: matches,
      });
    });
    store = new ChromaDB({
      collectionName: "memories",
      client: {
        getOrCreateCollection: jest.fn().mockResolvedValue({ get }),
      } as any,
    });
    await store.initialize();
  });

  it.each(["$not", "NOT"])(
    "excludes every member of an array under %s",
    async (operator) => {
      const [results] = await store.list({
        [operator]: [{ status: ["blocked", "closed"] }],
      });

      expect(results.map((result) => result.id)).toEqual(["open"]);
      expect(get).toHaveBeenCalledWith({
        where: { status: { $nin: ["blocked", "closed"] } },
        limit: 100,
      });
    },
  );

  it("keeps De Morgan grouping for a negated array and sibling field", async () => {
    const [results] = await store.list({
      $not: [{ status: ["blocked", "closed"], category: "x" }],
    });

    expect(results.map((result) => result.id)).toEqual([
      "open",
      "other-category",
    ]);
  });

  it("matches the equivalent negated explicit in operator", async () => {
    const [arrayResults] = await store.list({
      $not: [{ status: ["blocked", "closed"] }],
    });
    const [operatorResults] = await store.list({
      $not: [{ status: { in: ["blocked", "closed"] } }],
    });

    expect(arrayResults).toEqual(operatorResults);
  });

  it("preserves positive array membership filters", async () => {
    const [results] = await store.list({ status: ["blocked", "closed"] });

    expect(results.map((result) => result.id)).toEqual([
      "blocked",
      "closed",
      "other-category",
    ]);
  });

  it("preserves negated scalar filters", async () => {
    const [results] = await store.list({ $not: [{ status: "blocked" }] });

    expect(results.map((result) => result.id)).toEqual(["closed", "open"]);
  });
});
