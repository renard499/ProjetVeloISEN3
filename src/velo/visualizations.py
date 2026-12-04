"""Graphiques texte et export des stations en GeoJSON."""

import json
from collections.abc import Mapping, Sequence

from velo.gbfs import Station
from velo.query import METRICS, QueryResultRow, format_metric_value

MAP_METRICS = ("bikes", "docks", *METRICS)


def query_plot(
    rows: Sequence[QueryResultRow], metrics: Sequence[str], names: Mapping[str, str]
) -> str:
    """Tracer une série de barres par métrique en conservant ses unités."""
    lines = []
    for metric in metrics:
        lines.append(f"Graphique : {metric}")
        values = [row.metrics[metric] for row in rows]
        scale = 1.0 if metric.endswith("_rate") else max(values) or 1.0
        for row, value in zip(rows, values, strict=True):
            name = names.get(str(row.key))
            label = f"{row.key} ({name})" if name is not None else row.label
            bar = "#" * round(32 * (value / scale))
            lines.append(f"{label} | {bar:<32} {format_metric_value(metric, value)}")
    return "\n".join(lines)


def station_geojson(
    stations: Sequence[Station], values: Mapping[str, int | float], metric: str
) -> str:
    """Exporter les stations sous forme de points colorés par valeur."""
    highest = (
        1.0
        if metric.endswith("_rate")
        else max(
            (
                values[station.station_id]
                for station in stations
                if station.station_id in values
            ),
            default=0,
        )
    )
    features = []
    for station in stations:
        value = values.get(station.station_id)
        color = "#808080"
        if value is not None:
            ratio = value / highest if highest else 0
            color = f"#{round(220 - 175 * ratio):02x}{round(70 + 75 * ratio):02x}{round(65 + 140 * ratio):02x}"
        features.append(
            {
                "type": "Feature",
                "id": station.station_id,
                "geometry": {
                    "type": "Point",
                    "coordinates": [station.longitude, station.latitude],
                },
                "properties": {
                    "name": station.name,
                    "metric": metric,
                    "value": value,
                    "marker-color": color,
                },
            }
        )
    return json.dumps(
        {"type": "FeatureCollection", "features": features},
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
    )
