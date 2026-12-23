// 새 소식 알림. 읽던 화면은 그대로 두고, "보기"를 눌러야 바뀐다.
export default function Toast({ events, onShow, onLater }) {
  const more = events.length - 1
  return (
    <div className="toast" role="status">
      <b>새 소식 {events.length}개가 들어왔어요</b>
      <p className="sm">
        {events[0].title_ko}
        {more > 0 && ` 외 ${more}개`}
      </p>
      <div>
        <button type="button" onClick={onShow}>
          보기
        </button>
        <button type="button" onClick={onLater}>
          나중에
        </button>
      </div>
    </div>
  )
}
