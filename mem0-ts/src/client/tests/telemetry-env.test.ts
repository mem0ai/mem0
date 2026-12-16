/**
 * MEM0_TELEMETRY must be read case-insensitively by the hosted client, like the
 * OSS SDK and the Python SDK. The FAQ documents MEM0_TELEMETRY=False (capital F).
 */
describe("client telemetry MEM0_TELEMETRY flag", () => {
  const original = process.env.MEM0_TELEMETRY;

  afterEach(() => {
    if (original === undefined) {
      delete process.env.MEM0_TELEMETRY;
    } else {
      process.env.MEM0_TELEMETRY = original;
    }
    jest.restoreAllMocks();
  });

  async function loadTelemetry(value: string | undefined) {
    if (value === undefined) {
      delete process.env.MEM0_TELEMETRY;
    } else {
      process.env.MEM0_TELEMETRY = value;
    }
    let mod: typeof import("../telemetry") | undefined;
    jest.isolateModules(() => {
      mod = jest.requireActual("../telemetry");
    });
    return mod!;
  }

  test.each(["false", "False", "FALSE"])(
    "MEM0_TELEMETRY=%s disables telemetry and sends nothing",
    async (value) => {
      const fetchSpy = jest
        .spyOn(global, "fetch")
        .mockResolvedValue(new Response("ok"));
      const { telemetry, isTelemetryEnabled } = await loadTelemetry(value);

      expect(isTelemetryEnabled()).toBe(false);
      expect(await telemetry.captureEvent("id", "client.add")).toBe(false);
      expect(
        await telemetry.captureIdentify("anon-id", "user@example.com"),
      ).toBe(false);
      expect(fetchSpy).not.toHaveBeenCalled();
    },
  );

  test.each([undefined, "true", "True"])(
    "MEM0_TELEMETRY=%s keeps telemetry enabled",
    async (value) => {
      const { isTelemetryEnabled } = await loadTelemetry(value);
      expect(isTelemetryEnabled()).toBe(true);
    },
  );
});
