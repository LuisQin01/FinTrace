import json
import subprocess
import sys


def test_doctor_reports_real_dependency_and_missing_config(tmp_path):
    result = subprocess.run([sys.executable, '-m', 'fintrace', 'doctor', '--store', str(tmp_path)], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report['relate_version'] == '1.4.0'
    assert report['storage_status'] == 'empty'
