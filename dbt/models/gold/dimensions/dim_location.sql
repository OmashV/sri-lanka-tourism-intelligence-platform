select
    {{ dimensional_key(['location_id']) }} as location_key,
    location_id,
    initcap(translate(location_id, '_-', '  ')) as location_name,
    latitude,
    longitude
from {{ ref('locations') }}
