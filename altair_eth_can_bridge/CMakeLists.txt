cmake_minimum_required(VERSION 3.8)
project(altair_eth_can_bridge)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# 依存パッケージの探索
find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(can_msgs REQUIRED)
find_package(altair_interfaces REQUIRED)

# 実行可能ターゲット
add_executable(eth_can_bridge_node src/eth_can_bridge_node.cpp)
target_compile_features(eth_can_bridge_node PUBLIC cxx_std_17)
target_link_libraries(eth_can_bridge_node PRIVATE
  rclcpp::rclcpp
  ${can_msgs_TARGETS}
  ${altair_interfaces_TARGETS}
)

# インストール設定
install(TARGETS
  eth_can_bridge_node
  DESTINATION lib/${PROJECT_NAME}
)

ament_package()
