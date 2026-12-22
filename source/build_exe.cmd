@echo off
rem 一键重新打包 G15 性能中心（产物输出到上一级目录）
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] 创建虚拟环境...
    py -3 -m venv .venv || python -m venv .venv || goto :fail
)
echo [2/3] 安装依赖...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :fail
echo [3/3] 打包 EXE...
".venv\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --windowed --uac-admin ^
    --name "G15性能中心" --icon "%CD%\assets\app.ico" ^
    --distpath ".." --workpath "..\.build_tmp\work" --specpath "..\.build_tmp" ^
    --hidden-import win32timezone app.py || goto :fail
echo.
echo 完成：..\G15性能中心.exe
exit /b 0

:fail
echo 构建失败，请检查上面的错误信息。
exit /b 1
