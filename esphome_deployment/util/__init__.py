import json
import logging
from os import PathLike
from pathlib import Path
from typing import Optional, Any, Dict, List

from ruamel.yaml import YAML
from ruamel.yaml.comments import TaggedScalar, CommentedMap
from ruamel.yaml.constructor import RoundTripConstructor
from ruamel.yaml.nodes import SequenceNode

LOGGER = logging.getLogger(__name__)

INCLUDE_TAG = '!include'
# ESPHome includes all YAML files of a directory for these tags
INCLUDE_DIR_TAGS = {
    '!include_dir_list',
    '!include_dir_merge_list',
    '!include_dir_named',
    '!include_dir_merge_named',
}


class EspHomeYamlConstructor(RoundTripConstructor):
    """
    Accepts the YAML merge key together with an include ("<<: !include file.yaml"), which ESPHome supports.
    The include is kept as the value of a regular "<<" key instead of being merged.
    """

    def flatten_mapping(self, node: Any) -> Any:
        for key_node, value_node in node.value:
            if key_node.tag != 'tag:yaml.org,2002:merge':
                continue
            merged_nodes = value_node.value if isinstance(value_node, SequenceNode) else [value_node]
            if any(merged_node.tag == INCLUDE_TAG for merged_node in merged_nodes):
                key_node.tag = 'tag:yaml.org,2002:str'
        return super().flatten_mapping(node)


def calculate_md5_file(file_path: PathLike | str) -> Optional[str]:
    """
    Calculate the MD5 checksum of a file.

    :param file_path: Path to the file.
    :return: MD5 checksum as a hexadecimal string, or None if the file does not exist, is not a file, or if file_path is None.
    """
    if file_path is None:
        return None
    if isinstance(file_path, str):
        file_path = Path(file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    if not file_path.is_file():
        raise ValueError(f"Path is not a file: {file_path}")

    import hashlib
    hash_md5 = hashlib.md5()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            hash_md5.update(chunk)
    return hash_md5.hexdigest()


def calculate_md5_string(content: Any) -> str:
    """
    Calculate the MD5 checksum of a string.

    :param content: The input string.
    :return: MD5 checksum as a hexadecimal string.
    """
    import hashlib
    hash_md5 = hashlib.md5()
    if isinstance(content, dict):
        content = json.dumps(content)
    if not isinstance(content, str):
        content = str(content)
    hash_md5.update(content.encode('utf-8'))
    return hash_md5.hexdigest()


def find_included_header_file_paths(data: Any) -> List[Path]:
    """
    Find the paths of the C/C++ files and directories that are included via "esphome: includes:"
    and "esphome: includes_c:".

    :param data: The input data.
    :return: A list of included paths. System headers ("<...>") are not part of it.
    """
    if not isinstance(data, dict):
        return []
    esphome_section = data.get('esphome')
    if not isinstance(esphome_section, dict):
        return []

    included_paths = []
    for key in ('includes', 'includes_c'):
        include_list = esphome_section.get(key) or []
        if not isinstance(include_list, list):
            # ESPHome accepts a single value as well as a list
            include_list = [include_list]
        for include in include_list:
            if not isinstance(include, str):
                continue
            if include.startswith('<') and include.endswith('>'):
                continue
            included_paths.append(Path(include))
    return included_paths


def calculate_md5_yaml_recursive(root_path: Path, file_path: Path) -> str:
    """
    Calculate the MD5 checksum of a YAML-like data structure recursively,
    where the "recursive" refers to handling !include tags.

    :param root_path: The root path for resolving header file includes.
    :param file_path: The path to the YAML file.
    :return: MD5 checksum as a hexadecimal string.
    """
    data = load_yaml_file(file_path)
    header_files = find_included_header_file_paths(data)
    included_paths = find_included_paths(data)

    result = calculate_md5_file(file_path)
    for included_file_path in included_paths:
        absolute_included_path = (file_path.parent / included_file_path).resolve()
        if _is_unresolvable(absolute_included_path, file_path):
            continue
        included_md5 = calculate_md5_yaml_recursive(root_path, absolute_included_path)
        result += included_md5

    for included_dir_path in find_included_directory_paths(data):
        absolute_included_dir_path = (file_path.parent / included_dir_path).resolve()
        for included_file in _list_files(absolute_included_dir_path, "*.yaml"):
            result += str(included_file.relative_to(absolute_included_dir_path))
            result += calculate_md5_yaml_recursive(root_path, included_file)

    for header_file in header_files:
        absolute_header_path = (root_path / header_file).resolve()
        if _is_unresolvable(absolute_header_path, file_path):
            continue
        if absolute_header_path.is_dir():
            for included_file in _list_files(absolute_header_path, "*"):
                result += str(included_file.relative_to(absolute_header_path))
                result += calculate_md5_file(included_file)
        else:
            result += calculate_md5_file(absolute_header_path)

    return calculate_md5_string(result)


def _is_unresolvable(path: Path, included_by: Path) -> bool:
    """
    Whether the path contains a substitution ("${name}"), which only ESPHome can resolve.
    """
    if '$' not in str(path) or path.exists():
        return False
    LOGGER.warning(
        f"Changes of '{path.name}', included by '{included_by}', can't be detected because its path contains a substitution. "
        f"Use the '--force' flag after changing it.")
    return True


def _list_files(directory: Path, pattern: str) -> List[Path]:
    """
    List all files in a directory recursively in a stable order, skipping hidden files, directories and secrets.
    """
    if not directory.is_dir():
        raise FileNotFoundError(f"Directory not found: {directory}")
    return sorted(
        file for file in directory.rglob(pattern)
        if file.is_file()
        and file.name != 'secrets.yaml'
        and not any(part.startswith('.') for part in file.relative_to(directory).parts)
    )


def find_included_paths(data: Any) -> List[Path]:
    """
    Recursively find all file paths included via !include tags in the given data structure.

    :param data: The input data (can be dict, list, or primitive types).
    :return: A list of included file paths.
    """
    if isinstance(data, TaggedScalar):
        return [Path(data.value)] if data.tag.trval == INCLUDE_TAG else []
    if isinstance(data, CommentedMap) and data.tag.trval == INCLUDE_TAG:
        return [Path(data.get("file"))]

    included_paths = []
    if isinstance(data, dict):
        for value in data.values():
            included_paths.extend(find_included_paths(value))
    elif isinstance(data, list):
        for item in data:
            included_paths.extend(find_included_paths(item))
    return included_paths


def find_included_directory_paths(data: Any) -> List[Path]:
    """
    Recursively find all directories included via the !include_dir_* tags in the given data structure.

    :param data: The input data (can be dict, list, or primitive types).
    :return: A list of included directory paths.
    """
    if isinstance(data, TaggedScalar):
        return [Path(data.value)] if data.tag.trval in INCLUDE_DIR_TAGS else []

    included_paths = []
    if isinstance(data, dict):
        for value in data.values():
            included_paths.extend(find_included_directory_paths(value))
    elif isinstance(data, list):
        for item in data:
            included_paths.extend(find_included_directory_paths(item))
    return included_paths


def find_configuration_file(directory: Path, name: str) -> Path:
    """
    Get the path of a device configuration, which can have the extension ".yaml" or ".yml".

    :param directory: Path to the directory of the configurations.
    :param name: Name of the configuration (filename without extension).
    :return: Path to the ".yml" file if only that one exists, otherwise the path to the ".yaml" file.
    """
    yaml_file = directory / f"{name}.yaml"
    yml_file = directory / f"{name}.yml"
    if yml_file.exists() and not yaml_file.exists():
        return yml_file
    return yaml_file


def load_yaml_file(file_path: Path) -> Optional[Dict]:
    """
    Load a YAML file and return its content as a dictionary.

    :param file_path: Path to the YAML file.
    :return: Content of the YAML file as a dictionary, or None if loading fails.
    """
    with file_path.open('r') as f:
        yaml = YAML(typ='rt', pure=True)
        yaml.Constructor = EspHomeYamlConstructor
        return yaml.load(f)


def load_json_file(file_path: Path) -> Optional[Dict]:
    """
    Load a JSON file and return its content as a dictionary.

    :param file_path: Path to the JSON file.
    :return: Content of the JSON file as a dictionary, or None if loading fails.
    """
    with file_path.open('r', encoding='utf-8') as f:
        data = json.load(f)
        if not isinstance(data, dict):
            return None
        return data
