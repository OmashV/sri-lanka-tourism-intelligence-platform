{% macro dimensional_key(columns) -%}
    md5(jsonb_build_array({{ columns | join(', ') }})::text)
{%- endmacro %}

{% macro normalized_country(label) -%}
    lower(btrim(regexp_replace(normalize({{ label }}, NFKC), '[[:space:]]+', ' ', 'g')))
{%- endmacro %}

{% macro country_identity(label) -%}
    case
        when {{ label }} is null or {{ label }} in ('', 'others', 'unknown', 'unspecified') then 'unspecified'
        else {{ label }}
    end
{%- endmacro %}

{% macro growth_pct(current_count, prior_count) -%}
    100 * ({{ current_count }}::numeric - {{ prior_count }}::numeric) / nullif({{ prior_count }}, 0)
{%- endmacro %}

{% macro temperature_c(value, unit) -%}
    case lower(btrim({{ unit }}))
        when '°c' then {{ value }}
        when '°f' then ({{ value }} - 32) * 5 / 9
    end
{%- endmacro %}

{% macro precipitation_mm(value, unit) -%}
    case lower(btrim({{ unit }}))
        when 'mm' then {{ value }}
        when 'cm' then {{ value }} * 10
        when 'inch' then {{ value }} * 25.4
    end
{%- endmacro %}
