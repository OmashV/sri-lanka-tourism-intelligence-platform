{% macro row_parity(left_relation, right_relation, left_columns, right_columns=none) -%}
    {%- set right_columns = right_columns if right_columns is not none else left_columns -%}
    (
        select {{ left_columns | join(', ') }} from {{ left_relation }}
        except all
        select {{ right_columns | join(', ') }} from {{ right_relation }}
    )
    union all
    (
        select {{ right_columns | join(', ') }} from {{ right_relation }}
        except all
        select {{ left_columns | join(', ') }} from {{ left_relation }}
    )
{%- endmacro %}

{% test unique_grain(model, columns) %}
    select {{ columns | join(', ') }}, count(*) as row_count
    from {{ model }}
    group by {{ columns | join(', ') }}
    having count(*) > 1
{% endtest %}
