module.exports = async function handler(req, res) {
  if (req.method !== "GET") {
    return res.status(405).json({ error: "Method not allowed" });
  }

  const supabaseUrl = process.env.SUPABASE_URL;
  const supabaseKey = process.env.SUPABASE_KEY;

  if (!supabaseUrl || !supabaseKey) {
    return res.status(500).json({ error: "Faltan SUPABASE_URL o SUPABASE_KEY en Vercel" });
  }

  try {
    const baseUrl = supabaseUrl.replace(/\/+$/, "");
    const endpoint =
      `${baseUrl}/rest/v1/ranking_repeticiones` +
      `?select=paciente_id,nombre,max_repeticiones,total_series,ultima_sesion` +
      `&order=max_repeticiones.desc,ultima_sesion.desc` +
      `&limit=15`;

    const headers = { apikey: supabaseKey };
    if (supabaseKey.startsWith("eyJ")) {
      headers.Authorization = `Bearer ${supabaseKey}`;
    }

    const response = await fetch(endpoint, { headers });
    if (!response.ok) {
      const detalle = await response.text();
      return res.status(response.status).json({ error: "Error en Supabase", detalle });
    }

    const datos = await response.json();
    res.setHeader("Cache-Control", "s-maxage=10, stale-while-revalidate=30");
    return res.status(200).json(datos);
  } catch (err) {
    return res.status(500).json({ error: "Error interno consultando el ranking" });
  }
};