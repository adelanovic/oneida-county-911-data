/* Hosted pages fetch compressed binary records; offline copies retain embedded data. */
window.loadOneidaData = async function () {
  const config = JSON.parse(document.getElementById("data").textContent);
  const widths = { t: 2, a: 1, c: 1, d: 2, h: 1, l: 2, u: 1, m: 1, i: 4,
    k: 2, s: 2, z: 4, q: 1, p: 1, f: 2, v: 2, r: 2 };
  const types = { 1: Uint8Array, 2: Uint16Array, 4: Uint32Array };
  let data;
  if (config.metadataUrl) {
    if (config.formatVersion !== 2 || !Array.isArray(config.recordsUrls)) throw new Error("Unsupported map data version.");
    async function fetchAsset(url) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 180000);
      try {
        const response = await fetch(url, { cache: "force-cache", signal: controller.signal });
        if (!response.ok) throw new Error(`Map data request failed (${response.status}).`);
        const buffer = await response.arrayBuffer();
        const bytes = new Uint8Array(buffer);
        // Hosts may apply Content-Encoding to .gz files; fetch then already decoded it.
        if (bytes[0] !== 0x1f || bytes[1] !== 0x8b) return buffer;
        if (typeof DecompressionStream === "undefined") throw new Error("Please use an updated browser to open this map.");
        return await new Response(new Blob([buffer]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
      } finally { clearTimeout(timeout); }
    }
    const [metadata, ...buffers] = await Promise.all([config.metadataUrl, ...config.recordsUrls].map(fetchAsset));
    data = JSON.parse(new TextDecoder().decode(metadata));
    if (data.formatVersion !== 2 || !buffers.length || data.records.length !== buffers.length ||
        data.years.length !== buffers.length || data.total !== data.records.reduce((n,p) => n + p.count, 0)) {
      throw new Error("Incomplete map data. Please reload.");
    }
    const records = {};
    for (const [key, width] of Object.entries(widths)) records[key] = new types[width](data.total);
    let start = 0;
    for (const [i, binary] of buffers.entries()) {
      const part = data.records[i];
      if (part.year !== data.years[i] || binary.byteLength !== part.bytes ||
          !Number.isSafeInteger(part.count) || part.count <= 0) throw new Error("Incomplete map data. Please reload.");
      for (const [key, width] of Object.entries(widths)) {
        const field = part.fields[key];
        if (!field || field.width !== width || !Number.isSafeInteger(field.offset) ||
            field.offset < 0 || field.offset % 4 || field.offset + width * part.count > binary.byteLength) {
          throw new Error("Invalid map data. Please reload.");
        }
        const slice = new types[width](binary, field.offset, part.count);
        if (["t","a","c","u"].includes(key)) {
          const ids = field.ids;
          if (!Array.isArray(ids) || ids.some(id => !Number.isInteger(id) || id < 0 || id >= 256 ** width))
            throw new Error("Invalid map data dictionary.");
          for (let j = 0; j < slice.length; j++) {
            if (slice[j] >= ids.length) throw new Error("Invalid map data index.");
            records[key][start+j] = ids[slice[j]];
          }
        } else records[key].set(slice, start);
      }
      start += part.count;
    }
    data.records = records;
  } else {
    data = config;
    for (const [key, width] of Object.entries(widths)) {
      const bytes = Uint8Array.from(atob(data.records[key]), ch => ch.charCodeAt(0));
      data.records[key] = new types[width](bytes.buffer);
      if (data.records[key].length !== data.total) throw new Error("Incomplete offline map data.");
    }
  }
  return data;
};
