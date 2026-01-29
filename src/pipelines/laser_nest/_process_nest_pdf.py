# PDF processing
from datetime import datetime
import logging
import re
import os
import csv
import fitz

from utils import logger

# Regex patterns
nest_time_pattern = re.compile(r"Time Est:\s*([\d:]{5,8})")
nest_id_pattern = re.compile(r"NestID:\s*(\d+)")
nest_date_pattern = re.compile(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+[A-Za-z]+\s+\d{1,2},\s+\d{4}")
nest_material_pattern = re.compile(r"Material:\s*(\S+)")
part_pattern = re.compile(r"Part Name:\s*(.+?)\s+Comment:\s*(\S+)\s+.*?Time Est:\s*([\d:]{5,8})", re.DOTALL)
quantity_pattern = re.compile(r"Quantity:\s*(\d+)")
weight_pattern = re.compile(r"Weight:\s*(\d*\.\d+)")
parts_header_pattern = re.compile(r"Parts:\s*(\d+)")

def _extract_nest_metadata(page_text):
    nest_time_match = nest_time_pattern.search(page_text)
    nest_time = nest_time_match.group(1) if nest_time_match else "N/A"

    nestid_match = nest_id_pattern.search(page_text)
    NestID = nestid_match.group(1) if nestid_match else "N/A"
    nest_material_match = nest_material_pattern.search(page_text)
    nest_material = nest_material_match.group(1) if nest_material_match else "N/A"
    nest_date_match = nest_date_pattern.search(page_text)

    if nest_date_match:
        nest_date = _parse_nest_date(nest_date_match.group(0))
    else:
        nest_date = "N/A"

    return {
        'nest_time': nest_time,  # Pass raw time string
        'NestID': NestID,
        'nest_material': nest_material,
        'nest_date': nest_date
    }

def _parse_nest_date(raw_nest_date):
    try:
        parsed_nest_date = datetime.strptime(raw_nest_date, "%A, %B %d, %Y")
        return parsed_nest_date.strftime("%A, %B %d, %Y")
    except ValueError:
        return "N/A"

def _extract_nest_parts(page_text):
    logging.debug("Extracting parts from page text")
    part_matches = part_pattern.findall(page_text)
    quantity_matches = quantity_pattern.findall(page_text)
    weight_matches = weight_pattern.findall(page_text)
    parts = []
    for idx, match in enumerate(part_matches):
        part_name, mo_comment, part_time = match
        quantity = quantity_matches[idx] if idx < len(quantity_matches) else "1"
        part_weight = weight_matches[idx] if idx < len(weight_matches) else "N/A"
        # Removed time_to_seconds conversion
        parts.append({
            "part_name": part_name.strip(),
            "mo_comment": mo_comment.strip(),
            "part_time_est": part_time.strip(),  # Pass raw time string
            "quantity": quantity.strip(),
            "part_weight": part_weight.strip()
        })
    logging.debug(f"Extracted {len(parts)} parts from page text")
    return parts

def _process_pdf_pages(doc, metadata, file_info):
        part_data = []
        total_part_count = 0
        # Get expected number of parts from metadata if available
        total_parts_header = metadata.get('total_parts_header', None)
        num_pages = len(doc)
        page_num = 0
        while page_num < num_pages:
            text = doc.load_page(page_num).get_text("text")
            parts = _extract_nest_parts(text)
            total_part_count += len(parts)
            for part in parts:
                part_data.append({
                    "file_name": file_info['name'],
                    "file_path": file_info['path'],
                    "NestID": metadata['NestID'],
                    "nest_date": metadata['nest_date'],
                    "nest_material": metadata['nest_material'],
                    "nest_time_est": metadata['nest_time'].strip(),  # Pass raw time string
                    "part_name": part["part_name"],
                    "part_time_est": part["part_time_est"],
                    "mo_comment": part["mo_comment"],
                    "quantity": part["quantity"],
                    "part_weight": part["part_weight"]
                })
            # Stop if we've found all expected parts
            if total_parts_header is not None and total_part_count >= total_parts_header:
                break
            # For legacy behavior, stop after 3 pages if total_parts_header is not available
            if total_parts_header is None and page_num >= 3:
                break
            page_num += 1
        return part_data, total_part_count

def process_pdf(file_input):
    if isinstance(file_input, str):
        file_path = file_input
        file_name = os.path.basename(file_path)
        file_info = {'path': file_path, 'name': file_name}
    else:
        file_info = file_input
        file_path = file_info['path']
        file_name = file_info['name']

    try:
        # Check if file is accessible before processing
        try:
            with open(file_path, 'rb') as test_file:
                pass
        except (IOError, OSError, PermissionError) as e:
            logging.error(f"Cannot access {file_name}: {e}")
            return {
                'file_info': file_info,
                'nest_date': "N/A",
                'parts': [],
                'status': 'access_error'
            }
            
        with fitz.open(file_path) as doc:
            first_page = doc[0]
            first_page_text = first_page.get_text("text") # type: ignore
            metadata = _extract_nest_metadata(first_page_text)

            if metadata['NestID'] == "N/A" or metadata['nest_time'] == "N/A":
                logging.error(f"Skipping {file_name} (missing Nest ID or Time)")
                return {
                    'file_info': file_info,
                    'nest_date': metadata['nest_date'],
                    'parts': [],
                    'status': 'no_data'
                }

            parts_match = parts_header_pattern.search(first_page_text)
            total_parts_header = int(parts_match.group(1)) if parts_match else None
            metadata['total_parts_header'] = total_parts_header
            part_data, total_part_count = _process_pdf_pages(doc, metadata, file_info)

            if total_part_count != total_parts_header:
                logging.error(f"Mismatch: {file_name} reports {total_parts_header} parts, but {total_part_count} were extracted.")
            else:
                logging.info(f"Verified {total_part_count} parts in {file_name}.")

            return {
                'file_info': file_info,
                'nest_date': metadata['nest_date'],
                'parts': part_data,
                'status': 'success'
            }

    except Exception as e:
        logging.error(f"Error processing {file_name}: {e}")
        return {
            'file_info': file_info,
            'nest_date': "N/A",
            'parts': [],
            'status': 'error'
        }


def _save_to_csv(result, csv_path):
    """Save processing result to CSV file."""
    parts = result.get('parts', [])
    if not parts:
        logging.warning("No parts data to save to CSV")
        return
    
    # Define CSV headers
    headers = [
        'file_name', 'file_path', 'NestID', 'nest_date', 'nest_material',
        'nest_time_est', 'nest_time_est_seconds', 'part_name', 'part_time_est',
        'part_time_est_seconds', 'mo_comment', 'quantity', 'part_weight'
    ]
    
    with open(csv_path, 'w', newline='', encoding='utf-8') as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=headers)
        writer.writeheader()
        writer.writerows(parts)
    
    logging.info(f"Saved {len(parts)} parts to CSV: {csv_path}")


def process_pdf_to_csv(file_path, csv_path=None):
    """Process PDF and save results to CSV file."""
    result = process_pdf(file_path)
    
    if csv_path is None:
        # Generate CSV filename based on PDF filename
        base_name = os.path.splitext(os.path.basename(file_path))[0]
        csv_path = f"{base_name}_parts.csv"
    
    _save_to_csv(result, csv_path)
    return result, csv_path
    



if __name__ == "__main__":
    logger.setup_logging()
