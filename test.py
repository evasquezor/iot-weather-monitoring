import os, influxdb_client
from dotenv import load_dotenv
load_dotenv()

query = '''
import "influxdata/influxdb/schema"
schema.fieldKeys(bucket: "ual-minute-calibration",
  predicate: (r) => r.topic == "sensors/calibration/ual-3", start: -24h)
'''
with influxdb_client.InfluxDBClient(url="https://influx.urbanairlab.hn",
        token=os.getenv("INFLUXDB_TOCKEN"), org="urban-air-lab") as client:
    for table in client.query_api().query(query):
        for record in table.records:
            print(record.get_value())