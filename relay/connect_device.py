"""Interactive setup for an existing Windows user. No credentials in arguments."""
from getpass import getpass
import os
from pathlib import Path
import subprocess
import sys

import agent


def yes(prompt):
    return input(prompt + " [д/Н] ").strip().casefold() in ("да", "д", "yes", "y")


def pair_claude():
    from worker import config_path
    import hashlib
    import json
    import shutil
    profile="claude"
    if not agent.file_for(profile).is_file():
        raise SystemExit("Нет профиля claude. Сначала запустите connect-device.cmd.")
    if not shutil.which("claude"):
        raise SystemExit("Установите Claude Code и войдите в него на этом устройстве.")
    token=agent.load(profile)
    state=agent.api(token,"state")
    candidates=[d for d in state["devices"] if d.get("approved") and d["policy"]["submit"]
                and d["policy"]["role"]=="primary" and d["machine"]!=agent.machine_id(token)]
    if len(candidates)!=1:
        raise SystemExit("Нужен один основной координатор. Для ручного выбора откройте connect-device.cmd.")
    sender=candidates[0]
    print("Координатор",sender["device"],"· подключение №",sender["connection"])
    print("Клиент сообщает нагрузку, время простоя, блокировку, питание, CLI и версии программ.")
    print("Claude будет получать задачи и выбранные файлы от координатора. Используется ваша квота.")
    if not yes("Разрешить фоновую работу Claude при соблюдении правил устройства?"):
        return
    args=[sys.executable,"-B",str(Path(__file__).with_name("setup_chat.py")),"device","--profile",profile,
          "--monitor","--worker","--coordinator",str(sender["connection"])]
    path=config_path(profile)
    if path.exists():
        old=json.loads(path.read_text())
        if old.get("identity")==hashlib.sha256(token.encode()).hexdigest():
            for name in ("repo","disk","reviewer"):
                if old.get(name):
                    args += ["--"+name,old[name]]
            if old.get("sync"):
                args.append("--sync-env")
    subprocess.run(args,check=True)
    print("Теперь в разделе «Устройства» сохраните роль и разрешите совместную работу с Claude.")


def main():
    if os.name != "nt" or sys.version_info < (3, 10):
        raise SystemExit("Нужны Windows и Python 3.10 или новее.")
    print("Кисель в Айти · Устройства команды")
    if sys.argv[1:]==["--claude"]:
        return pair_claude()
    profiles = [p.stem for p in agent.STORE.glob("*.dpapi") if p.stem != "owner"]
    default = profiles[0] if len(profiles) == 1 else ""
    if profiles:
        print("Профили на этом устройстве · " + ", ".join(profiles))
    profile = input("Профиль агента латиницей, например claude или pc [" + default + "] ").strip() or default
    if profile == "owner":
        raise SystemExit("Выберите профиль агента.")
    if not agent.file_for(profile).is_file():
        if not agent.file_for(profile, True).is_file():
            device = input("Как назвать компьютер в команде? ").strip()
            name = input("К какому ящику подключиться? Например Claude ").strip()
            link = getpass("Вставьте одноразовую ссылку из раздела «Доступ» и нажмите Enter. Ввод скрыт. ")
            agent.join(profile, name, device, link.strip())
        print("Одобрите заявку в разделе «Доступ» на основном устройстве.")
        agent.finish(profile, 1200)
        if not agent.file_for(profile).is_file():
            raise SystemExit("После одобрения запустите мастер повторно с тем же профилем.")
    print("Команда увидит железо, нагрузку, питание, минуты простоя, блокировку, CLI и версии программ.")
    print("Задача Windows будет раз в минуту обновлять сводку и получать разрешённые поручения.")
    if not yes("Включить мониторинг и проверку окружения?"):
        return
    args = [sys.executable, "-B", str(Path(__file__).with_name("setup_chat.py")), "device",
            "--profile", profile, "--monitor", "--worker"]
    if yes("Разрешить получение кода и исполнение npm-скриптов доверенной ветки main от вашего имени?"):
        args += ["--repo", input("Доверенный репозиторий GitHub в формате владелец/репозиторий ").strip()]
        if yes("Подготавливать зависимости npm и uv по lock-файлам этого проекта?"):
            args += ["--sync-env"]
    if yes("Передавать отчёты и превью MP4 через синхронизируемую папку Яндекс Диска?"):
        options = [Path.home() / "YandexDisk", Path.home() / "Yandex.Disk", Path("D:/Yandex.Disk")]
        candidate = next((str(p) for p in options if p.is_dir()), "")
        folder = input("Папка Яндекс Диска [" + candidate + "] ").strip().strip('"') or candidate
        if not folder or not Path(folder).is_absolute():
            raise SystemExit("Укажите полный путь к существующей папке.")
        args += ["--disk", folder]
    if yes("Разрешить заключения Claude по типу операции и статусу с расходом вашей квоты?"):
        args += ["--reviewer", "claude"]
    if yes("Получать подзадачи и выбранные файлы от координатора для обработки через Claude с расходом квоты?"):
        state=agent.api(agent.load(profile),"state")
        allowed=[d for d in state["devices"] if d.get("approved") and d["policy"]["submit"]]
        for d in allowed:
            print("№", d["connection"], d["device"])
        if not allowed:
            raise SystemExit("Сначала разрешите координатору постановку задач в правилах устройства.")
        default=str(allowed[0]["connection"]) if len(allowed)==1 else ""
        key=input("Номер доверенного подключения ["+default+"] ").strip() or default
        if key not in [str(d["connection"]) for d in allowed]:
            raise SystemExit("Номер не найден. Повторите настройку.")
        args += ["--coordinator", key]
    subprocess.run(args, check=True)
    print("В почте откройте «Устройства» → «Настроить» и сохраните роль. Управление экраном выключено.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit("Подключение не завершено. Проверьте профиль и интернет. " + type(error).__name__)
