from setuptools import find_packages, setup

package_name = 'nav2_llm_commander'

setup(
    name=package_name,
    version='0.4.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/config', ['config/places.yaml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='sou4862ii-art',
    maintainer_email='285367716+sou4862ii-art@users.noreply.github.com',
    description='自然文の指示をLLMで場所の並びに変換し、Nav2でロボットを走らせるデモ',
    license='MIT',
    entry_points={
        'console_scripts': [
            'commander = nav2_llm_commander.commander:main',
            'go_to = nav2_llm_commander.go_to:main',
        ],
    },
)
