module.exports = {
  apps: [
    {
      name: 'uav-camera-mine-drone',
      script: __dirname + '/server/app.py',
      interpreter: __dirname + '/.venv311/Scripts/python.exe',
      cwd: __dirname + '/server',
      watch: false,
      autorestart: true,
      max_restarts: 5,
      min_uptime: '10s',
      restart_delay: 3000,
      exp_backoff_restart_delay: 200,
      env: {
        FLASK_ENV: 'production'
      }
    }
  ]
}
