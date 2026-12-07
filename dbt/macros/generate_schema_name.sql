{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if target.name == 'local' -%}
        {%- set schema_name = custom_schema_name | trim if custom_schema_name is not none else '' -%}
        {%- if schema_name not in ['silver', 'gold'] -%}
            {{ exceptions.raise_compiler_error("The local target requires a custom schema of silver or gold.") }}
        {%- endif -%}
    {%- elif custom_schema_name is none -%}
        {%- set schema_name = target.schema -%}
    {%- else -%}
        {%- set schema_name = target.schema ~ '_' ~ (custom_schema_name | trim) -%}
    {%- endif -%}

    {%- if schema_name | trim | lower in ['staging', 'audit'] -%}
        {{ exceptions.raise_compiler_error("dbt cannot create relations in the staging or audit schema.") }}
    {%- endif -%}

    {{ schema_name }}
{%- endmacro %}
