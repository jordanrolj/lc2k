# Proof replay is offline. Configure only checks hashes and the exported schema.
get_filename_component(LC2K_REPOSITORY_ROOT "${LC2K_REAL_SOURCE}/../.." REALPATH)
set(LC2K_EXPORT_MANIFEST "${LC2K_REPOSITORY_ROOT}/backend/generated/manifest.json")
set(LC2K_EXPORT_CHECKER "${LC2K_REPOSITORY_ROOT}/backend/tools/check_generated_export.py")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
             "${LC2K_EXPORT_MANIFEST}" "${LC2K_EXPORT_CHECKER}")
execute_process(COMMAND "${Python3_EXECUTABLE}" "${LC2K_EXPORT_CHECKER}"
                        --root "${LC2K_REPOSITORY_ROOT}"
                RESULT_VARIABLE LC2K_CHECK_EXIT OUTPUT_VARIABLE LC2K_CHECK_JSON
                ERROR_VARIABLE LC2K_CHECK_ERROR OUTPUT_STRIP_TRAILING_WHITESPACE)
if(NOT LC2K_CHECK_EXIT EQUAL 0)
  # The native target does not depend on generated arithmetic or a solver.
  set(LC2K_CHECK_JSON "{\"valid\":0,\"reason\":\"offline export integrity checker unavailable\",\"pool_hash\":\"\",\"structured_valid\":0,\"template_id\":\"\",\"template_hash\":\"\",\"and_id\":\"\",\"proof_hash\":\"\",\"dependencies\":[]}")
endif()
string(JSON LC2K_GENERATED_RULES_VALID GET "${LC2K_CHECK_JSON}" valid)
string(JSON LC2K_GENERATED_RULES_REASON GET "${LC2K_CHECK_JSON}" reason)
string(JSON LC2K_GENERATED_POOL_HASH_EXPECTED GET "${LC2K_CHECK_JSON}" pool_hash)
string(JSON LC2K_STRUCTURED_MUL_VALID GET "${LC2K_CHECK_JSON}" structured_valid)
string(JSON LC2K_STRUCTURED_TEMPLATE_ID GET "${LC2K_CHECK_JSON}" template_id)
string(JSON LC2K_STRUCTURED_TEMPLATE_HASH GET "${LC2K_CHECK_JSON}" template_hash)
string(JSON LC2K_STRUCTURED_AND_ID GET "${LC2K_CHECK_JSON}" and_id)
string(JSON LC2K_STRUCTURED_PROOF_HASH GET "${LC2K_CHECK_JSON}" proof_hash)
string(JSON LC2K_DEPENDENCY_COUNT LENGTH "${LC2K_CHECK_JSON}" dependencies)
if(LC2K_DEPENDENCY_COUNT GREATER 0)
  math(EXPR LC2K_DEPENDENCY_LAST "${LC2K_DEPENDENCY_COUNT}-1")
  foreach(LC2K_INDEX RANGE 0 ${LC2K_DEPENDENCY_LAST})
    string(JSON LC2K_DEPENDENCY GET "${LC2K_CHECK_JSON}" dependencies ${LC2K_INDEX})
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
                 "${LC2K_REPOSITORY_ROOT}/${LC2K_DEPENDENCY}")
  endforeach()
endif()
configure_file("${LC2K_REAL_SOURCE}/LC2KGeneratedConfig.h.in"
               "${CMAKE_CURRENT_BINARY_DIR}/LC2KGeneratedConfig.h" @ONLY)
include_directories("${CMAKE_CURRENT_BINARY_DIR}" "${LC2K_REPOSITORY_ROOT}/backend/generated")
message(STATUS "LC2K generated rules enabled=${LC2K_GENERATED_RULES_VALID}: ${LC2K_GENERATED_RULES_REASON}")
message(STATUS "LC2K structured mul enabled=${LC2K_STRUCTURED_MUL_VALID}")
