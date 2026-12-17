cmake_minimum_required(VERSION 3.8)
project(altair_can_bridge)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# find dependencies
find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(can_msgs REQUIRED)
find_package(altair_interfaces REQUIRED)
find_package(ament_index_cpp REQUIRED)

# Executable
add_executable(can_bridge_node src/can_bridge_node.cpp)
target_compile_features(can_bridge_node PUBLIC cxx_std_17)
target_link_libraries(can_bridge_node PRIVATE
  rclcpp::rclcpp
  ${can_msgs_TARGETS}
  ${altair_interfaces_TARGETS}
  ament_index_cpp::ament_index_cpp
)

# Install
install(TARGETS
  can_bridge_node
  DESTINATION lib/${PROJECT_NAME}
)

install(DIRECTORY scripts
  DESTINATION share/${PROJECT_NAME}
  USE_SOURCE_PERMISSIONS
)

ament_package()
