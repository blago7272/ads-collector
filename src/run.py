import os
import sys
import logging
import pandas as pd
from datetime import date, datetime, timedelta
from dotenv import load_dotenv
import argparse
import json
import yaml

# Ensure the project root is on the Python path when executing as a script
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.providers import PROVIDER_CLASSES
from src.storages import STORAGE_CLASSES
from src.utils import setup_logging, fetch_secret

logger = logging.getLogger(__name__)

# --- CONFIGURATION ---

load_dotenv()


DEFAULT_DATE = (date.today() - timedelta(days=1)).isoformat()


def normalize_data(df, provider):
    df['account_type'] = provider
    df['account_id'] = pd.to_numeric(df['account_id'], errors='coerce')
    df['campaign_id'] = pd.to_numeric(df['campaign_id'], errors='coerce')
    df['adset_id'] = pd.to_numeric(df['adset_id'], errors='coerce')
    df['ad_id'] = pd.to_numeric(df['ad_id'], errors='coerce')
    df['spend'] = pd.to_numeric(df['spend'], errors='coerce')
    df['impressions'] = pd.to_numeric(df['impressions'], errors='coerce')
    df['clicks'] = pd.to_numeric(df['clicks'], errors='coerce')
    if 'date_start' in df.columns:
        df['date'] = pd.to_datetime(df['date_start'])
    else:
        df['date'] = pd.to_datetime(df['date'])

    for col in ['date_start', 'date_stop']:
        if col in df.columns:
            df.drop(columns=[col], inplace=True)
    
    return df

# Main runner
 if __name__ == '__main__':
            setup_logging()
            parser = argparse.ArgumentParser(
                description="Collect advertising data driven by a JSON/YAML config"
            )
            parser.add_argument(
                "--config",
                "-c",
                required=True,
                help="Path to JSON or YAML configuration file",
            )
            args = parser.parse_args()

            # Load config
            cfg_path = args.config
            with open(cfg_path, 'rb') as f:
                if cfg_path.endswith(('.yaml', '.yml')):
                    cfg = yaml.safe_load(f)
                else:
                    cfg = json.load(f)

            # Parse dates
            dates_cfg = cfg.get("dates", {})
            start_str = dates_cfg.get("start_date")
            end_str = dates_cfg.get("end_date")
            if not start_str or not end_str:
                logger.error("Config must include dates.start_date and dates.end_date")
                sys.exit(1)
            start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_str, "%Y-%m-%d").date()

            # Collect from providers
            all_dfs = []
            for pconf in cfg.get("providers", []):
                name = pconf.get("name")
                cls = PROVIDER_CLASSES.get(name)
                if not cls:
                    logger.warning("Unknown provider: %s", name)
                    continue

                # Resolve credentials (supports *_secret via Secret Manager)
                creds = pconf.get("credentials", {})
                resolved_creds = {}
                for key, val in creds.items():
                    if key.endswith("_secret"):
                        real_key = key[:-len("_secret")]
                        resolved_creds[real_key] = fetch_secret(val)
                    else:
                        resolved_creds[key] = val

                account_ids = pconf.get("account_ids")
                options = pconf.get("options", {})

                provider = cls(account_ids=account_ids, options=options, **resolved_creds)
                logger.info("Fetching data from %s provider...", name)
                records = provider.fetch_data(start_date, end_date)
                if not records:
                    continue

                df = pd.DataFrame(records)
                df = normalize_data(df, name)
                all_dfs.append(df)

            if not all_dfs:
                logger.info("No data fetched. Exiting.")
                sys.exit(0)

            # Concatenate and sort
            data = pd.concat(all_dfs, ignore_index=True)
            data = data.sort_values("date")
            output_name = f"ads_data_{start_date}_to_{end_date}"

            # Persist to storages
            for sconf in cfg.get("storages", []):
                name = sconf.get("name")
                cls = STORAGE_CLASSES.get(name)
                if not cls:
                    logger.warning("Unknown storage: %s", name)
                    continue

                opts = sconf.get("options", {})
                resolved_opts = {}
                for key, val in opts.items():
                    if key.endswith("_secret") and isinstance(val, str):
                        real_key = key[:-len("_secret")]
                        resolved_opts[real_key] = fetch_secret(val)
                    else:
                        resolved_opts[key] = val

                storage = cls(**resolved_opts)
                storage.save(data, output_name)

            logger.info("Job completed: %s", output_name)
