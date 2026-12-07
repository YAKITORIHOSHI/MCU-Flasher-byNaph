# v2.1.0 returns the probed size but doesn't retain it for flash_start.
# Cache only a successful JEDEC result for this loader/attachment. This keeps
# flash_start from repeating the probe and falling back after the app's check.
set(path "src/esp_loader.c")
file(READ "${path}" source)
set(original "*flash_size = size_mapping[i].size;")
set(replacement "loader->_target_flash_size = size_mapping[i].size;\n            *flash_size = loader->_target_flash_size;")
string(FIND "${source}" "${replacement}" applied)
if(applied EQUAL -1)
    string(FIND "${source}" "${original}" match)
    if(match EQUAL -1)
        message(FATAL_ERROR "Review flash geometry caching for this Espressif release")
    endif()
    string(REPLACE "${original}" "${replacement}" source "${source}")
    file(WRITE "${path}" "${source}")
endif()
